"""Regression tests for the 2026-12-10 end-to-end validation review (findings H1, M1-M4, L1, L3-L5).

Fakes only: no network, no real project, no real keys.
"""

import copy
import json
import os
from pathlib import Path

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from career_intel import supabase_client as sbc
from career_intel.config import from_dict, load_config
from career_intel.ingest import ingest_batch
from career_intel.mock import batch, consistent, job
from career_intel.repository import Repository
from career_intel.supabase_store import build_payload

ROOT = Path(__file__).resolve().parent.parent


def _ingest(repo, cfg, jobs, run_id, **kw):
    return ingest_batch(json.dumps(batch([consistent(j, cfg) for j in jobs], run_id=run_id, **kw)),
                        repo, cfg)


# H1 -------------------------------------------------------------------------------
def test_older_rediscovery_never_moves_last_seen_backwards(cfg):
    repo = Repository()
    _ingest(repo, cfg, [job(1, discovered_at="2026-12-09T11:00:00Z")], "r1")
    before = copy.deepcopy(repo.state)
    _ingest(repo, cfg, [job(1, discovered_at="2026-12-01T11:00:00Z")], "r2")
    (j,) = repo.jobs().values()
    assert j["last_seen_at"] == "2026-12-09T11:00:00Z"
    # The database checks last_seen_at >= first_seen_at on every proposed row; an unchanged
    # job is not sent at all.
    rows = build_payload(before, repo.state)["jobs"]
    assert all(r["last_seen_at"] >= r["first_seen_at"] for r in rows)


def test_newer_rediscovery_moves_last_seen_forward_across_formats(cfg):
    repo = Repository()
    _ingest(repo, cfg, [job(1, discovered_at="2026-12-09T11:00:00Z")], "r1")
    (j,) = repo.jobs().values()
    j["last_seen_at"] = "2026-12-09T11:00:00+00:00"  # as read back from Supabase
    _ingest(repo, cfg, [job(1, discovered_at="2026-12-10T08:00:00Z")], "r2")
    assert j["last_seen_at"] == "2026-12-10T08:00:00Z"


# M1 -------------------------------------------------------------------------------
def test_float_discovered_count_is_sent_as_integer(cfg):
    repo = Repository()
    before = copy.deepcopy(repo.state)
    _ingest(repo, cfg, [job(1)], "r1", discovered_count=5.0)
    run = build_payload(before, repo.state)["run"]
    assert run["discovered_count"] == 5 and isinstance(run["discovered_count"], int)
    assert '"discovered_count": 5,' in json.dumps(run)


# M2 -------------------------------------------------------------------------------
def _prefs(**over):
    data = json.loads((ROOT / "config" / "preferences.example.json").read_text(encoding="utf-8"))
    for k, v in over.items():
        data[k] = v
    return data


def test_non_usd_target_is_refused():
    with pytest.raises(ValueError, match="USD"):
        from_dict(_prefs(salary={"currency": "BRL", "target_monthly": 15000}))


def test_threshold_below_database_rule_is_refused():
    with pytest.raises(ValueError, match="90"):
        from_dict(_prefs(minimum_match_exclusive=85))


def test_import_refuses_real_batches_with_example_preferences(monkeypatch, tmp_path, capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location("import_batch", ROOT / "scripts" / "import_batch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "load_dotenv", lambda path, only=None: None)  # never read the real .env
    for k, v in {"SUPABASE_URL": "https://abcdefghijklmnopqrst.supabase.co",
                 "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_FAKE",
                 "SUPABASE_SECRET_KEY": "sb_secret_FAKE",
                 "CI_OWNER_USER_ID": "11111111-2222-4333-8444-555555555555"}.items():
        monkeypatch.setenv(k, v)
    f = tmp_path / "real.json"
    f.write_text("{}", encoding="utf-8")
    assert mod.main([str(f)]) == 2  # stops before any network call
    assert "private preferences" in capsys.readouterr().out


# M3 -------------------------------------------------------------------------------
def test_dashboard_env_loader_never_loads_the_secret(monkeypatch, tmp_path):
    f = tmp_path / ".env"
    f.write_text("SUPABASE_URL=u\nSUPABASE_PUBLISHABLE_KEY=p\nSUPABASE_SECRET_KEY=s\n"
                 "CI_OWNER_USER_ID=o\nCI_BACKEND=supabase\n", encoding="utf-8")
    sbc.load_dotenv(f, only=sbc.DASHBOARD_ENV)
    assert "SUPABASE_SECRET_KEY" not in os.environ and "CI_OWNER_USER_ID" not in os.environ
    assert os.environ["SUPABASE_PUBLISHABLE_KEY"] == "p"
    for k in ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY"):
        monkeypatch.delenv(k)


def test_dashboard_uses_the_allow_list():
    src = (ROOT / "dashboard" / "app.py").read_text(encoding="utf-8")
    assert "load_dotenv(ROOT / \".env\", only=sbc.DASHBOARD_ENV)" in src
    assert "SUPABASE_SECRET_KEY" not in sbc.DASHBOARD_ENV


# M4 -------------------------------------------------------------------------------
def test_reposted_job_returns_from_system_archive_to_new(cfg):
    repo = Repository()
    _ingest(repo, cfg, [job(1, availability="expired")], "r1")
    (jid,) = repo.jobs()
    assert repo.get_application(jid)["stage"] == "Archived"
    _ingest(repo, cfg, [job(1, discovered_at="2026-12-10T11:00:00Z")], "r2")
    app = repo.get_application(jid)
    assert app["stage"] == "New" and app["history"][-1] == {**app["history"][-1], "by": "system"}


def test_reposted_job_keeps_a_stage_the_user_chose(cfg):
    repo = Repository()
    _ingest(repo, cfg, [job(1)], "r1")
    (jid,) = repo.jobs()
    repo.user_set_stage(jid, "Archived")
    _ingest(repo, cfg, [job(1, discovered_at="2026-12-10T11:00:00Z")], "r2")
    assert repo.get_application(jid)["stage"] == "Archived"


def test_reactivation_payload_is_a_system_change(cfg):
    repo = Repository()
    _ingest(repo, cfg, [job(1, availability="expired")], "r1")
    before = copy.deepcopy(repo.state)
    _ingest(repo, cfg, [job(1, discovered_at="2026-12-10T11:00:00Z")], "r2")
    (app,) = build_payload(before, repo.state)["applications"]
    assert app == {**app, "stage": "New", "is_new": False, "history": [{"stage": "New"}]}


# L1 -------------------------------------------------------------------------------
def test_select_never_truncates_when_server_caps_rows_below_page_size():
    total, cap, calls = 1205, 500, []

    def handler(req):
        off = int(req.url.params["offset"])
        n = max(0, min(cap, total - off))
        calls.append(off)
        return httpx.Response(200, json=[{"i": off + i} for i in range(n)],
                              headers={"Content-Range": f"{off}-{off + n - 1}/{total}"})

    s = sbc.Settings(url="https://abcdefghijklmnopqrst.supabase.co", publishable_key="p",
                     secret_key="sb_secret_FAKE")
    rows = sbc.service_client(s, httpx.MockTransport(handler)).select("jobs", "id", {}, "id.asc")
    assert [r["i"] for r in rows] == list(range(total)) and calls == [0, 500, 1000]


# L3 -------------------------------------------------------------------------------
def _run_main(root: str) -> None:
    import importlib
    import sys

    sys.path.insert(0, root)
    importlib.import_module("dashboard.app").main()


@pytest.fixture
def supabase_mode(monkeypatch):
    monkeypatch.setenv("CI_BACKEND", "supabase")
    monkeypatch.setenv("SUPABASE_URL", "https://abcdefghijklmnopqrst.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_FAKE")
    monkeypatch.setattr(sbc, "load_dotenv", lambda path, only=None: None)


class _EmptyClient:
    def select(self, *a):
        return []

    def close(self):
        pass


def _expired_session_app(monkeypatch, error):
    def refuse(settings, session):
        raise error

    monkeypatch.setattr(sbc, "refresh", refuse)
    monkeypatch.setattr(sbc, "user_client", lambda s, session: _EmptyClient())
    at = AppTest.from_function(_run_main, args=(str(ROOT),), default_timeout=60)
    at.session_state["sb_session"] = {"access_token": "a", "refresh_token": "r", "expires_at": 0,
                                      "user_id": "u", "email": "e"}
    return at.run()


def test_network_error_during_refresh_keeps_the_user_signed_in(supabase_mode, monkeypatch):
    at = _expired_session_app(monkeypatch, sbc.SupabaseError("auth refresh failed: network error"))
    assert not at.exception and "sb_session" in at.session_state
    assert at.title[0].value != "Sign in"


def test_refused_refresh_signs_the_user_out(supabase_mode, monkeypatch):
    at = _expired_session_app(monkeypatch, sbc.AuthError("auth refresh failed (HTTP 400)"))
    assert not at.exception and at.title[0].value == "Sign in"


# L4 -------------------------------------------------------------------------------
def test_agent_run_errors_are_not_rendered_as_live_markdown(cfg, tmp_path, monkeypatch):
    store = tmp_path / "s.json"
    repo = Repository(store)
    _ingest(repo, cfg, [job(1)], "r1", errors=["see [details](https://evil.example)"])
    monkeypatch.setenv("CI_STORE_PATH", str(store))

    def run(root):
        import importlib
        import sys
        sys.path.insert(0, root)
        importlib.import_module("dashboard.app").page_overview()

    at = AppTest.from_function(run, args=(str(ROOT),), default_timeout=60).run()
    (w,) = [w for w in at.warning if "evil" in w.value]
    assert "\\[details\\]" in w.value


# L5 -------------------------------------------------------------------------------
def test_source_type_filled_when_first_seen_in_a_source_check(cfg):
    repo = Repository()
    repo.record_source_check({"name": "Board X", "url": "https://x.example/", "status": "success",
                              "note": None}, "r0", "2026-12-09T00:00:00Z")
    _ingest(repo, cfg, [job(1, sources=[{"name": "Board X", "type": "board",
                                         "url": "https://x.example/1"}])], "r1")
    assert repo.state["sources"]["Board X"]["type"] == "board"


def test_example_config_still_loads():
    assert load_config(ROOT / "config" / "preferences.example.json").version == "example-1.0"
