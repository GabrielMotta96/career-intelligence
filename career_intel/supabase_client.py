"""Minimal Supabase client (Auth + Data API) built on httpx.

Why not the official SDK: Supabase's API-key guide says publishable (sb_publishable_...) and
secret (sb_secret_...) keys belong on the ``apikey`` header, not ``Authorization: Bearer``;
the Python SDK sends the key as a Bearer token whenever no user is signed in. This client
puts each credential exactly where the docs say:

* secret key (import script only):  ``apikey: <secret>``                    -> service_role
* dashboard, signed-in user:         ``apikey: <publishable>`` + ``Authorization: Bearer
                                      <user access token>``               -> authenticated

Keys and tokens are never put in URLs, never logged and never included in error messages.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

PAGE_SIZE = 1000  # Supabase's default Data API row limit per request
TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_CLOUD_URL = re.compile(r"https://[a-z0-9]{20}\.supabase\.co")
_LOCAL_URL = re.compile(r"http://(127\.0\.0\.1|localhost)(:\d{2,5})?")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class SupabaseError(RuntimeError):
    """A failed Supabase call. Messages never contain keys or tokens."""


class AuthError(SupabaseError):
    """Sign-in or session refresh was refused."""


# ---------------------------------------------------------------- settings
DASHBOARD_ENV = frozenset({"SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "CI_BACKEND",
                           "CI_PREFERENCES_PATH", "CI_STORE_PATH", "APP_ENV"})


def load_dotenv(path: str | Path, only: frozenset[str] | None = None) -> None:
    """Read KEY=value lines into os.environ without overriding variables already set.

    ``only`` limits which keys are loaded (the dashboard never loads the secret key)."""
    path = Path(path)
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ and (only is None or key in only):
            os.environ[key] = value


@dataclass(frozen=True)
class Settings:
    url: str
    publishable_key: str = field(repr=False)
    secret_key: str = field(default="", repr=False)
    owner_id: str = ""


def settings_from_env(*, need_secret: bool = False) -> Settings:
    """Validate the Supabase settings. Problems are reported by name, never by value."""
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    pub = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "").strip()
    secret = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    owner = os.environ.get("CI_OWNER_USER_ID", "").strip().lower()
    problems = []
    if not (_CLOUD_URL.fullmatch(url) or _LOCAL_URL.fullmatch(url)):
        problems.append("SUPABASE_URL must look like https://<project-ref>.supabase.co")
    if not pub.startswith("sb_publishable_"):
        problems.append("SUPABASE_PUBLISHABLE_KEY must start with sb_publishable_")
    if need_secret:
        if not secret.startswith("sb_secret_"):
            problems.append("SUPABASE_SECRET_KEY must start with sb_secret_")
        if not _UUID.fullmatch(owner):
            problems.append("CI_OWNER_USER_ID must be your user's UUID")
    if problems:
        raise SupabaseError("Supabase settings: " + "; ".join(problems))
    return Settings(url=url, publishable_key=pub, secret_key=secret if need_secret else "",
                    owner_id=owner)


# ---------------------------------------------------------------- errors
def _raise_for(resp: httpx.Response, what: str) -> None:
    if resp.is_success:
        return
    detail = ""
    try:
        body = resp.json()
        if isinstance(body, dict):
            code = body.get("code") or body.get("error_code") or body.get("error") or ""
            msg = body.get("message") or body.get("msg") or body.get("error_description") or ""
            detail = f" {code}: {msg}".rstrip(": ")
    except ValueError:
        pass
    cls = AuthError if resp.status_code in (400, 401, 403) and what.startswith("auth") else SupabaseError
    raise cls(f"{what} failed (HTTP {resp.status_code}){detail}")


def _total(content_range: str | None) -> int | None:
    # PostgREST: "0-24/321" (or "*/0" when empty). None when no exact total was sent.
    try:
        return int((content_range or "").rsplit("/", 1)[1])
    except (IndexError, ValueError):
        return None


def _send(http: httpx.Client, what: str, method: str, url: str, **kw) -> httpx.Response:
    try:
        resp = http.request(method, url, **kw)
    except httpx.HTTPError as exc:  # message may contain the URL, which holds no secret
        raise SupabaseError(f"{what} failed: network error ({type(exc).__name__})") from None
    _raise_for(resp, what)
    return resp


# ---------------------------------------------------------------- data API
class RestClient:
    """Data API (PostgREST) calls with one credential set."""

    def __init__(self, url: str, api_key: str, access_token: str | None = None,
                 transport: httpx.BaseTransport | None = None):
        headers = {"apikey": api_key, "Accept": "application/json"}
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        self._http = httpx.Client(base_url=f"{url}/rest/v1", headers=headers, timeout=TIMEOUT,
                                  transport=transport)

    def close(self) -> None:
        self._http.close()

    def select(self, table: str, columns: str, filters: dict[str, str], order: str) -> list[dict]:
        """All matching rows. Pages until the exact total is read, so a server row cap
        smaller than PAGE_SIZE can never silently truncate the result. A read that ends
        short of the announced total is an error, never a quietly partial result; without
        an announced total it pages until an empty page."""
        rows: list[dict] = []
        total: int | None = None
        while True:
            params = {"select": columns, "order": order, "limit": str(PAGE_SIZE),
                      "offset": str(len(rows)), **filters}
            resp = _send(self._http, f"read {table}", "GET", f"/{table}", params=params,
                         headers={"Prefer": "count=exact"})
            page = resp.json()
            if not isinstance(page, list):
                raise SupabaseError(f"read {table} failed: unexpected response shape")
            if total is None:
                total = _total(resp.headers.get("content-range"))
            if not page:
                if total is not None and len(rows) < total:
                    raise SupabaseError(f"read {table} incomplete: {len(rows)} of {total} rows "
                                        "(rows changed during the read or a page was lost)")
                return rows
            rows.extend(page)
            if total is not None and len(rows) >= total:
                return rows

    def update(self, table: str, values: dict, filters: dict[str, str]) -> int:
        resp = _send(self._http, f"update {table}", "PATCH", f"/{table}", params=filters,
                     json=values, headers={"Prefer": "return=representation"})
        return len(resp.json())

    def rpc(self, function: str, args: dict) -> Any:
        resp = _send(self._http, f"call {function}", "POST", f"/rpc/{function}", json=args)
        return resp.json() if resp.content else None


def service_client(settings: Settings, transport: httpx.BaseTransport | None = None) -> RestClient:
    """Secret-key client. Only for scripts/import_batch.py — never the dashboard."""
    if not settings.secret_key:
        raise SupabaseError("the secret key is not loaded")
    return RestClient(settings.url, settings.secret_key, transport=transport)


def user_client(settings: Settings, session: dict,
                transport: httpx.BaseTransport | None = None) -> RestClient:
    return RestClient(settings.url, settings.publishable_key, session["access_token"],
                      transport=transport)


# ---------------------------------------------------------------- auth
def _session(body: dict) -> dict:
    user = body.get("user") or {}
    expires_at = body.get("expires_at") or int(time.time()) + int(body.get("expires_in") or 3600)
    return {"access_token": body["access_token"], "refresh_token": body["refresh_token"],
            "expires_at": int(expires_at), "user_id": user.get("id"), "email": user.get("email")}


def _auth_http(settings: Settings, transport) -> httpx.Client:
    return httpx.Client(base_url=f"{settings.url}/auth/v1", timeout=TIMEOUT, transport=transport,
                        headers={"apikey": settings.publishable_key})


def sign_in(settings: Settings, email: str, password: str,
            transport: httpx.BaseTransport | None = None) -> dict:
    with _auth_http(settings, transport) as http:
        resp = _send(http, "auth sign-in", "POST", "/token", params={"grant_type": "password"},
                     json={"email": email, "password": password})
    return _session(resp.json())


def refresh(settings: Settings, session: dict,
            transport: httpx.BaseTransport | None = None) -> dict:
    with _auth_http(settings, transport) as http:
        resp = _send(http, "auth refresh", "POST", "/token",
                     params={"grant_type": "refresh_token"},
                     json={"refresh_token": session["refresh_token"]})
    return _session(resp.json())


def sign_out(settings: Settings, session: dict,
             transport: httpx.BaseTransport | None = None) -> None:
    with _auth_http(settings, transport) as http:
        try:
            http.post("/logout", params={"scope": "local"},
                      headers={"Authorization": f"Bearer {session['access_token']}"})
        except httpx.HTTPError:
            pass  # the local session is dropped regardless


def needs_refresh(session: dict, margin: int = 120) -> bool:
    return int(session.get("expires_at") or 0) - margin <= time.time()
