"""The private-config SQL generator refuses unverified profiles and the public example (fictional data)."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("ppc", ROOT / "scripts" / "prepare_private_config.py")
ppc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ppc)

EXAMPLE = json.loads((ROOT / "config" / "preferences.example.json").read_text(encoding="utf-8"))
PRIVATE = {**EXAMPLE, "version": "fictional-private-1", "salary": {"currency": "USD", "target_monthly": 4100}}
OWNER = "11111111-2222-4333-8444-555555555555"
OK_PROFILE = "Status: approved\nFictional candidate: 10 years of SEO leadership.\n"


def test_builds_one_insert_with_versions():
    sql = ppc.build_sql(PRIVATE, OK_PROFILE, OWNER, "remote-1.0", "1.0")
    assert sql.count("insert into public.search_preferences") == 1 and "now()" in sql
    assert "remote-1.0" in sql and "4100" in sql and sql.strip().endswith("commit;")
    code = "\n".join(ln for ln in sql.lower().splitlines() if not ln.startswith("--"))
    assert "delete" not in code and "update " not in code and "drop " not in code


@pytest.mark.parametrize("profile", [
    "Fictional candidate.\n",                                  # not approved
    "Status: draft\nFictional.\n",
    "Status: approved\nGoogle Ads certification (pending).\n",
    "Status: approved\nTeam size: to confirm\n",
    "Status: approved\nDegree wording UNCONFIRMED\n",
    "Status: approved\nTODO: dates\n",
])
def test_refuses_unverified_or_unapproved_profiles(profile):
    with pytest.raises(ppc.Refused):
        ppc.build_sql(PRIVATE, profile, OWNER, "remote-1.0", "1.0")


def test_refuses_the_public_illustrative_preferences():
    with pytest.raises(ppc.Refused, match="illustrative"):
        ppc.build_sql(EXAMPLE, OK_PROFILE, OWNER, "remote-1.0", "1.0")


@pytest.mark.parametrize("owner, version",
                         [("x'); drop table jobs; --", "1"), (OWNER, "1'; --"), (OWNER, "")])
def test_refuses_bad_owner_or_version(owner, version):
    with pytest.raises((ppc.Refused, ValueError)):
        ppc.build_sql(PRIVATE, OK_PROFILE, owner, version or "", "1.0")


def test_refuses_an_output_outside_ignored_folders(tmp_path):
    prefs = tmp_path / "p.json"
    prefs.write_text(json.dumps(PRIVATE), encoding="utf-8")
    prof = tmp_path / "profile.md"
    prof.write_text(OK_PROFILE, encoding="utf-8")
    args = ["--preferences", str(prefs), "--profile", str(prof), "--owner", OWNER, "--profile-version", "r1",
            "--rubric-version", "1.0"]
    assert ppc.main([*args, "--out", "docs/leak.sql"]) == 2
    assert not (ROOT / "docs" / "leak.sql").exists()
