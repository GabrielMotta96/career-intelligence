"""Prepare (NOT upload) the SQL that stores the approved private configuration for the connector.

Writes one SQL file into a git-ignored folder. The owner reviews it and runs it in the Supabase
SQL Editor only after approving the profile. Nothing is sent anywhere by this script.

Refuses when:
- the preferences file is not a valid engine configuration (same checks as the engine), or its
  pay target is the public illustrative one (config/preferences.example.json);
- the profile file is not explicitly marked "Status: approved", or still contains "pending",
  "unconfirmed", "to confirm", "draft" or "TODO" anywhere: unverified qualifications must not
  reach the evaluator;
- the output path is not inside profile/ or backups/ (both git-ignored).

Usage:
  .venv\\Scripts\\python scripts\\prepare_private_config.py --preferences profile\\search_preferences.json ^
      --profile profile\\remote\\professional_profile.approved.md --owner <user uuid> ^
      --profile-version remote-1.0 --rubric-version 1.0 --out backups\\private_config.sql
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from career_intel.config import DEFAULT_PREFERENCES, from_dict  # noqa: E402

UNVERIFIED = re.compile(r"\b(pending|unconfirmed|to confirm|draft|todo)\b", re.IGNORECASE)
PRIVATE_DIRS = ("profile", "backups")
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,59}")


class Refused(Exception):
    pass


def build_sql(preferences: dict, profile_text: str, owner: str, profile_version: str,
              rubric_version: str) -> str:
    cfg = from_dict(preferences)  # raises on an invalid configuration
    example = from_dict(json.loads(DEFAULT_PREFERENCES.read_text(encoding="utf-8")))
    if cfg.target_monthly_usd == example.target_monthly_usd and cfg.version == example.version:
        raise Refused("these are the public illustrative preferences, not the private ones")
    if not re.search(r"^\s*status:\s*approved\b", profile_text, re.IGNORECASE | re.MULTILINE):
        raise Refused('the profile is not marked "Status: approved"')
    hit = UNVERIFIED.search(profile_text)
    if hit:
        raise Refused(f'the profile still contains "{hit.group(0)}": resolve every unverified item first')
    for name, v in (("profile version", profile_version), ("rubric version", rubric_version)):
        if not VERSION_RE.fullmatch(v):
            raise Refused(f"{name} must be 1-60 characters of letters, digits, '.', '_' or '-'")
    owner = str(uuid.UUID(owner))
    payload = json.dumps(preferences, ensure_ascii=True, separators=(",", ":"))
    tag = "ci_" + secrets.token_hex(8)
    while f"${tag}$" in payload or f"${tag}$" in profile_text:  # pragma: no cover
        tag = "ci_" + secrets.token_hex(8)
    q = f"${tag}$"
    return "\n".join([
        "-- Career Intelligence: approved private configuration. CONTAINS PRIVATE DATA: never commit or",
        "-- share; delete after use. Run once in the Supabase SQL Editor, only after approving it.",
        "begin;",
        "insert into public.search_preferences",
        "  (owner_id, version, config, approved_at, profile_version, rubric_version, profile_text)",
        f"values ('{owner}', {q}{cfg.version}{q}, {q}{payload}{q}::jsonb, now(),",
        f"        {q}{profile_version}{q}, {q}{rubric_version}{q}, {q}{profile_text}{q});",
        "select version, profile_version, rubric_version, approved_at from public.search_preferences",
        f"  where owner_id = '{owner}' order by approved_at desc limit 1;",
        "commit;",
        "",
    ])


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--preferences", required=True)
    ap.add_argument("--profile", required=True)
    ap.add_argument("--owner", required=True)
    ap.add_argument("--profile-version", required=True)
    ap.add_argument("--rubric-version", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = (ROOT / a.out).resolve() if not Path(a.out).is_absolute() else Path(a.out).resolve()
    if not any(out.is_relative_to(ROOT / d) for d in PRIVATE_DIRS):
        print("refused: --out must be inside profile/ or backups/ (git-ignored)")
        return 2
    try:
        prefs = json.loads(Path(a.preferences).read_text(encoding="utf-8"))
        profile = Path(a.profile).read_text(encoding="utf-8")
        sql = build_sql(prefs, profile, a.owner, a.profile_version, a.rubric_version)
    except (Refused, ValueError, KeyError) as exc:
        print(f"refused: {exc}")
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(sql, encoding="utf-8")
    print(f"wrote {out} (review it, then run it in the SQL Editor; nothing was uploaded)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
