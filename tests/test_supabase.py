"""Supabase backend tests with fakes only: no network, no real project, no real keys.

The full engine + SQL round trip is verified separately against a throwaway local Postgres
(see README, "Supabase milestone"); these tests pin the Python-side contracts.
"""

import copy
import json
from pathlib import Path

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from career_intel import supabase_client as sbc
from career_intel.ingest import ingest_batch
from career_intel.repository import Repository
from career_intel.supabase_store import (
    SupabaseRepository,
    build_payload,
    ingest_to_supabase,
    load_state,
)

ROOT = Path(__file__).resolve().parent.parent
URL = "https://abcdefghijklmnopqrst.supabase.co"
PUB = "sb_publishable_FAKE"
SECRET = "sb_secret_FAKE"
OWNER = "11111111-2222-4333-8444-555555555555"
TABLES = ("automation_runs", "jobs", "evaluations", "sources", "source_checks", "job_sources",
          "applications", "application_stage_history", "quarantine", "ingestion_audit")


def settings(secret=True):
    return sbc.Settings(url=URL, publishable_key=PUB, secret_key=SECRET if secret else "",
                        owner_id=OWNER)


def sample(name="batch_mock_001.json") -> bytes:
    return (ROOT / "samples" / name).read_bytes()


class FakeClient:
    """select/update/rpc recorder with configurable table contents."""

    def __init__(self, tables=None, update_count=1):
        self.tables = {t: [] for t in TABLES} | (tables or {})
        self.calls = []
        self.update_count = update_count

    def select(self, table, columns, filters, order):
        assert filters == {"owner_id": f"eq.{OWNER}"}  # every read is scoped to the owner
        return copy.deepcopy(self.tables[table])

    def update(self, table, values, filters):
        self.calls.append(("update", table, values, filters))
        return self.update_count

    def rpc(self, fn, args):
        self.calls.append(("rpc", fn, args))
        return {"ok": True}


# ---------------------------------------------------------------- settings & secrecy
def env(monkeypatch, **values):
    base = {"SUPABASE_URL": URL, "SUPABASE_PUBLISHABLE_KEY": PUB,
            "SUPABASE_SECRET_KEY": SECRET, "CI_OWNER_USER_ID": OWNER}
    for k, v in (base | values).items():
        monkeypatch.setenv(k, v)


def test_settings_valid_and_keys_hidden_from_repr(monkeypatch):
    env(monkeypatch)
    s = sbc.settings_from_env(need_secret=True)
    assert s.secret_key == SECRET and s.owner_id == OWNER
    assert SECRET not in repr(s) and PUB not in repr(s)


def test_dashboard_settings_never_load_the_secret(monkeypatch):
    env(monkeypatch)
    assert sbc.settings_from_env().secret_key == ""


@pytest.mark.parametrize("bad_url", [
    "https://supabase.com/dashboard/project/abcdefghijklmnopqrst",  # the browser address
    "http://abcdefghijklmnopqrst.supabase.co",                       # not https
    "https://abcdefghijklmnopqrst.supabase.co/rest/v1",              # path after .co
])
def test_settings_reject_wrong_url_without_echoing_it(monkeypatch, bad_url):
    env(monkeypatch, SUPABASE_URL=bad_url)
    with pytest.raises(sbc.SupabaseError) as exc:
        sbc.settings_from_env()
    assert "SUPABASE_URL" in str(exc.value) and bad_url not in str(exc.value)


def test_settings_reject_swapped_keys_without_echoing_them(monkeypatch):
    env(monkeypatch, SUPABASE_PUBLISHABLE_KEY=SECRET, SUPABASE_SECRET_KEY=PUB)
    with pytest.raises(sbc.SupabaseError) as exc:
        sbc.settings_from_env(need_secret=True)
    assert SECRET not in str(exc.value) and PUB not in str(exc.value)


def test_load_dotenv_never_overrides_existing(monkeypatch, tmp_path):
    f = tmp_path / ".env"
    f.write_text("# comment\nCI_BACKEND=supabase\nSUPABASE_URL='x'\n", encoding="utf-8")
    monkeypatch.setenv("CI_BACKEND", "local")
    sbc.load_dotenv(f)
    import os
    assert os.environ["CI_BACKEND"] == "local" and os.environ["SUPABASE_URL"] == "x"


# ---------------------------------------------------------------- HTTP client
def transport(handler, seen):
    def wrapped(request: httpx.Request):
        seen.append(request)
        return handler(request)
    return httpx.MockTransport(wrapped)


def test_secret_key_only_on_apikey_header_never_bearer():
    seen = []
    c = sbc.service_client(settings(), transport(lambda r: httpx.Response(200, json=[]), seen))
    c.select("jobs", "id", {"owner_id": f"eq.{OWNER}"}, "id.asc")
    req = seen[0]
    assert req.headers["apikey"] == SECRET
    assert "authorization" not in req.headers  # Supabase: sb_ keys go on apikey only
    assert SECRET not in str(req.url)


def test_user_client_sends_publishable_key_and_user_token():
    seen = []
    c = sbc.user_client(settings(secret=False), {"access_token": "user-jwt"},
                        transport(lambda r: httpx.Response(200, json=[]), seen))
    c.select("jobs", "id", {}, "id.asc")
    assert seen[0].headers["apikey"] == PUB
    assert seen[0].headers["authorization"] == "Bearer user-jwt"


def test_select_reads_every_page():
    seen = []

    def handler(req):
        offset = int(req.url.params["offset"])
        n = sbc.PAGE_SIZE if offset == 0 else 5
        return httpx.Response(200, json=[{"i": offset + i} for i in range(n)],
                              headers={"Content-Range": f"{offset}-{offset + n - 1}/{sbc.PAGE_SIZE + 5}"})

    c = sbc.service_client(settings(), transport(handler, seen))
    rows = c.select("jobs", "id", {}, "id.asc")
    assert len(rows) == sbc.PAGE_SIZE + 5 and len(seen) == 2
    assert seen[0].url.params["order"] == "id.asc"  # stable order across pages


def test_http_error_message_has_no_secret():
    c = sbc.service_client(settings(), httpx.MockTransport(lambda r: httpx.Response(
        401, json={"message": "Invalid API key", "code": "42501"})))
    with pytest.raises(sbc.SupabaseError) as exc:
        c.rpc("ingest_apply", {})
    assert "HTTP 401" in str(exc.value) and SECRET not in str(exc.value)


def test_network_error_message_has_no_secret():
    def boom(request):
        raise httpx.ConnectError("connection refused", request=request)

    c = sbc.service_client(settings(), httpx.MockTransport(boom))
    with pytest.raises(sbc.SupabaseError) as exc:
        c.select("jobs", "id", {}, "id.asc")
    assert "network error" in str(exc.value) and SECRET not in str(exc.value)


def test_sign_in_and_rejection():
    seen = []

    def ok(req):
        return httpx.Response(200, json={"access_token": "a", "refresh_token": "r",
                                         "expires_in": 3600, "user": {"id": OWNER, "email": "e"}})

    s = sbc.sign_in(settings(secret=False), "e", "pw", transport(ok, seen))
    assert s["user_id"] == OWNER and not sbc.needs_refresh(s)
    assert seen[0].url.path == "/auth/v1/token" and seen[0].url.params["grant_type"] == "password"
    assert seen[0].headers["apikey"] == PUB and "authorization" not in seen[0].headers
    bad = httpx.MockTransport(lambda r: httpx.Response(
        400, json={"error_code": "invalid_credentials", "msg": "Invalid login credentials"}))
    with pytest.raises(sbc.AuthError):
        sbc.sign_in(settings(secret=False), "e", "wrong", bad)


# ---------------------------------------------------------------- import (diff + RPC)
def test_first_import_sends_one_atomic_payload(cfg):
    client = FakeClient()
    result, _ = ingest_to_supabase(sample(), client, OWNER, cfg)
    rpcs = [c for c in client.calls if c[0] == "rpc"]
    assert len(rpcs) == 1 and rpcs[0][1] == "ingest_apply"
    args = rpcs[0][2]
    assert args["p_owner"] == OWNER
    p = args["p_payload"]
    assert p["run"]["run_key"] == result.run_id and p["run"]["accepted"] == result.accepted
    assert len(p["evaluations"]) == result.accepted
    assert len(p["jobs"]) == result.new_jobs
    assert len(p["quarantine"]) == result.quarantined
    assert all(a["is_new"] for a in p["applications"])
    json.dumps(p)  # must be JSON-serialisable as sent


def test_dry_run_writes_nothing(cfg):
    client = FakeClient()
    _, payload = ingest_to_supabase(sample(), client, OWNER, cfg, save=False)
    assert payload is not None and client.calls == []


def test_replay_produces_no_payload(cfg):
    repo = Repository()
    ingest_batch(sample(), repo, cfg)
    before = copy.deepcopy(repo.state)
    assert ingest_batch(sample(), repo, cfg).replayed
    assert build_payload(before, repo.state) is None


def test_rejected_batch_sends_audit_only(cfg):
    repo = Repository()
    before = copy.deepcopy(repo.state)
    ingest_batch(b"{not json", repo, cfg)
    p = build_payload(before, repo.state)
    assert p["run"] is None and p["audit"][0]["outcome"] == "batch_rejected"
    assert not p["jobs"] and not p["evaluations"]


def test_payload_refuses_user_stage_changes(cfg):
    repo = Repository()
    ingest_batch(sample(), repo, cfg)
    before = copy.deepcopy(repo.state)
    repo.user_set_stage(next(iter(repo.jobs())), "Applied")
    with pytest.raises(ValueError, match="system stage"):
        build_payload(before, repo.state)


# ---------------------------------------------------------------- load mapping
def test_load_state_maps_rows_and_keeps_exact_scores():
    run_uuid = "aaaaaaaa-0000-4000-8000-000000000001"
    tables = {
        "automation_runs": [{"id": run_uuid, "run_key": "r1", "fingerprint": "f",
                             "schema_version": "1.1", "profile_version": "p", "rubric_version": "r",
                             "started_at": "s", "finished_at": "f", "ingested_at": "i",
                             "status": "success", "discovered_count": 1, "accepted": 1,
                             "new_jobs": 1, "duplicates": 0, "rejected": 0, "quarantined": 0,
                             "agent_errors": [], "item_errors": []}],
        "jobs": [{"id": "j1", "title": "T", "favorite": True}],
        "evaluations": [{"job_id": "j1", "run_id": run_uuid, "seq": 57,
                         "overall_score": "90.000000000000000000001"}],
        "sources": [{"id": "s1", "name": "Board", "source_type": "board", "home_url": None,
                     "last_checked_at": None, "last_success_at": None}],
        "job_sources": [{"job_id": "j1", "source_id": "s1", "listing_url": "https://b.example/1",
                         "run_id": run_uuid, "discovered_at": "d"}],
        "applications": [{"job_id": "j1", "stage": "Applied", "stage_set_manually": True,
                          "notes": None, "applied_at": None, "updated_at": "u"}],
        "application_stage_history": [{"job_id": "j1", "stage": "Applied", "changed_by": "user",
                                       "changed_at": "c"}],
    }
    st = load_state(FakeClient(tables).select, OWNER)
    assert st["runs"]["r1"]["result"]["persisted_ids"] == ["j1"]
    ev = st["evaluations"][0]
    assert ev["run_id"] == "r1" and ev["seq"] == 0
    assert ev["overall_score"] == "90.000000000000000000001"  # text, not a rounded float
    assert st["job_sources"][0]["name"] == "Board" and st["job_sources"][0]["run_id"] == "r1"
    app = st["applications"]["j1"]
    assert app["notes"] == "" and app["history"] == [{"stage": "Applied", "at": "c", "by": "user"}]
    assert "url" not in st["sources"]["Board"]


# ---------------------------------------------------------------- dashboard repository
def seeded_fake():
    return FakeClient({"jobs": [{"id": "j1", "title": "T", "favorite": False}]})


def test_favorite_written_with_owner_filter_then_local_copy_updated():
    client = seeded_fake()
    r = SupabaseRepository(client, OWNER)
    r.set_favorite("j1", True)
    assert client.calls == [("update", "jobs", {"favorite": True},
                             {"id": "eq.j1", "owner_id": f"eq.{OWNER}"})]
    assert r.get_job("j1")["favorite"] is True


def test_favorite_refused_by_database_leaves_local_copy_unchanged():
    client = seeded_fake()
    client.update_count = 0  # RLS filtered the row out
    r = SupabaseRepository(client, OWNER)
    with pytest.raises(KeyError):
        r.set_favorite("j1", True)
    assert r.get_job("j1")["favorite"] is False


def test_stage_change_goes_through_rpc():
    client = seeded_fake()
    r = SupabaseRepository(client, OWNER)
    r.user_set_stage("j1", "Interview", notes="call")
    assert client.calls == [("rpc", "set_application_stage",
                             {"p_job_id": "j1", "p_stage": "Interview", "p_notes": "call"})]
    assert r.get_application("j1")["stage"] == "Interview"


def test_invalid_stage_never_reaches_the_database():
    client = seeded_fake()
    r = SupabaseRepository(client, OWNER)
    with pytest.raises(ValueError):
        r.user_set_stage("j1", "Hired!")
    assert client.calls == []


# ---------------------------------------------------------------- dashboard shell
def test_dashboard_code_never_touches_the_secret_key():
    src = (ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")
    assert "SUPABASE_SECRET_KEY" not in src and "service_client" not in src
    assert "need_secret" not in src


def _run_main(root: str) -> None:
    import importlib
    import sys

    sys.path.insert(0, root)
    importlib.import_module("dashboard.app").main()


@pytest.fixture
def supabase_mode(monkeypatch):
    env(monkeypatch, SUPABASE_SECRET_KEY="", CI_OWNER_USER_ID="")
    monkeypatch.setenv("CI_BACKEND", "supabase")
    monkeypatch.setattr(sbc, "load_dotenv", lambda path, only=None: None)  # never read the real .env


def test_supabase_mode_requires_sign_in(supabase_mode):
    at = AppTest.from_function(_run_main, args=(str(ROOT),), default_timeout=60).run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.title[0].value == "Sign in"
    assert any(t.label == "Password" for t in at.text_input)


def test_supabase_mode_bad_url_shows_settings_error(supabase_mode, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://supabase.com/dashboard/project/x")
    at = AppTest.from_function(_run_main, args=(str(ROOT),), default_timeout=60).run()
    assert not at.exception and "SUPABASE_URL" in at.error[0].value


def _signed_in_app(monkeypatch, client):
    monkeypatch.setattr(sbc, "user_client", lambda s, session: client)
    at = AppTest.from_function(_run_main, args=(str(ROOT),), default_timeout=60)
    at.session_state["sb_session"] = {"access_token": "a", "refresh_token": "r",
                                      "expires_at": 4102444800, "user_id": OWNER, "email": "e"}
    return at.run()


class _Closable(FakeClient):
    def close(self):
        pass


def test_signed_in_empty_project_shows_import_hint(supabase_mode, monkeypatch):
    at = _signed_in_app(monkeypatch, _Closable())
    assert not at.exception, [e.message for e in at.exception]
    assert at.title[0].value == "Overview"
    assert any("import_batch.py" in i.value for i in at.info)


def test_signed_in_load_failure_shows_error_not_crash(supabase_mode, monkeypatch):
    class Failing(_Closable):
        def select(self, *a):
            raise sbc.SupabaseError("read jobs failed (HTTP 500)")

    at = _signed_in_app(monkeypatch, Failing())
    assert not at.exception, [e.message for e in at.exception]
    assert "Could not load data from Supabase" in at.error[0].value


# ---------------------------------------------------------------- backup


# ---- pagination safety (backup review 2026-12-11) ----------------------------------------
def _paged(pages, header):
    import httpx

    from career_intel.supabase_client import RestClient

    calls = iter(pages)

    def handler(request):
        body = next(calls)
        return httpx.Response(200, json=body, headers={"content-range": header} if header else {})

    return RestClient("https://x.invalid", "k", transport=httpx.MockTransport(handler))


def test_select_refuses_a_read_that_ends_short_of_the_total():
    import pytest

    from career_intel.supabase_client import SupabaseError

    client = _paged([[{"id": 1}], []], "0-0/3")
    with pytest.raises(SupabaseError, match="incomplete"):
        client.select("jobs", "*", {}, "id.asc")


def test_select_without_a_total_pages_until_empty():
    client = _paged([[{"id": 1}], [{"id": 2}], []], None)
    assert [r["id"] for r in client.select("jobs", "*", {}, "id.asc")] == [1, 2]


def test_select_stops_at_the_total():
    client = _paged([[{"id": 1}, {"id": 2}]], "0-1/2")
    assert len(client.select("jobs", "*", {}, "id.asc")) == 2
