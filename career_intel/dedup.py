"""Stable identifiers and duplicate keys.

Order of matching (cowork_prompt.md step 5):
1. ATS key: (ats_provider or "-", ats_id, normalised company)
2. canonical URL
3. normalised company + title + location -> only flagged as a *possible* duplicate,
   never merged automatically (distinct requisitions can share a title).
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Only well-known tracking keys are dropped. Generic keys such as "source", "ref" or "id"
# can identify a job on some sites, so they are kept.
TRACKING_PARAMS = {
    "gh_src", "lever-source", "lever-origin", "trk", "trackingid", "refid",
    "fbclid", "gclid", "msclkid", "mc_cid", "mc_eid",
}
COMPANY_SUFFIXES = {
    "inc", "llc", "ltd", "limited", "corp", "corporation", "co", "gmbh", "sa", "s.a", "bv",
    "plc", "ltda", "ag", "srl", "sl", "oy", "ab",
}


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.]", " ", text.lower())).strip()


def normalise_company(name: str) -> str:
    words = [w.strip(".") for w in _fold(name).split()]
    while words and words[-1] in COMPANY_SUFFIXES:
        words.pop()
    return " ".join(w for w in words if w)


def normalise_text(text: str | None) -> str:
    return _fold(text or "").replace(".", "")


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if ":" in host:  # IPv6 literal: keep the brackets, or the port becomes ambiguous
        host = f"[{host}]"
    port = parts.port
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    query.sort()
    # Hash-routed career sites ("#/job/123", "#!/job/123") identify the job in the fragment.
    fragment = parts.fragment if parts.fragment.startswith(("/", "!")) else ""
    return urlunsplit((scheme, netloc, path, urlencode(query), fragment))


def ats_key(job: dict) -> str | None:
    ats_id = (job.get("ats_id") or "").strip()
    if not ats_id:
        return None
    provider = (job.get("ats_provider") or "-").strip().lower()
    company = normalise_company(job["company"]) or _fold(job["company"])  # e.g. a company named "Inc."
    return f"{provider}|{ats_id.lower()}|{company}"


def fuzzy_key(job: dict) -> str:
    return "|".join(
        (normalise_company(job["company"]), normalise_text(job["title"]),
         normalise_text(job.get("location")))
    )
