"""Overlapping imports and torn reads (fakes only). The real-Postgres check of migration
20261211090000 runs separately (see docs/COWORK_INTEGRATION_PLAN.md, Testing)."""

import json

import pytest

from career_intel import supabase_store as store
from career_intel.mock import batch, consistent, job
from career_intel.supabase_client import SupabaseError

OWNER = "11111111-2222-4333-8444-555555555555"


class MemoryApi:
    """Keeps the owner's state as the engine sees it; ingest_apply mimics the database rule."""

    def __init__(self):
        self.state = None
        self.calls = []
        self.fail_next_with = None

    def select(self, table, columns, filters, order):
        self.calls.append(("select", table))
        return []  # an empty project

    def rpc(self, fn, args):
        self.calls.append(("rpc", args["p_payload"].get("base_runs")))
        if self.fail_next_with:
            err, self.fail_next_with = self.fail_next_with, None
            raise err
        return {"ok": True}


def _raw(cfg, run_id="r1"):
    return json.dumps(batch([consistent(job(1), cfg)], run_id=run_id))


def test_payload_states_which_data_it_was_computed_from(cfg):
    _, payload = store.ingest_to_supabase(_raw(cfg), MemoryApi(), OWNER, cfg, save=False)
    assert payload["base_runs"] == 0


def test_stale_refusal_is_recomputed_from_fresh_data(cfg):
    api = MemoryApi()
    api.fail_next_with = SupabaseError("call ingest_apply failed (HTTP 400) 40001: stale state")
    result, saved = store.ingest_to_supabase(_raw(cfg), api, OWNER, cfg)
    assert saved == {"ok": True}
    assert [c for c in api.calls if c[0] == "rpc"] == [("rpc", 0), ("rpc", 0)]


def test_other_errors_are_not_retried(cfg):
    api = MemoryApi()
    api.fail_next_with = SupabaseError("call ingest_apply failed (HTTP 400) 23514: check")
    with pytest.raises(SupabaseError, match="23514"):
        store.ingest_to_supabase(_raw(cfg), api, OWNER, cfg)
    assert len([c for c in api.calls if c[0] == "rpc"]) == 1


def test_gives_up_after_repeated_stale_refusals(cfg, monkeypatch):
    api = MemoryApi()

    def always_stale(fn, args):
        raise SupabaseError("call ingest_apply failed (HTTP 400) 40001: stale state")

    api.rpc = always_stale
    with pytest.raises(SupabaseError, match="40001"):
        store.ingest_to_supabase(_raw(cfg), api, OWNER, cfg)


def _rows(n_runs):
    return [{"id": f"run-{i}", "run_key": f"k{i}"} for i in range(n_runs)]


def test_load_state_rereads_when_an_import_commits_midway(monkeypatch):
    counts = iter([1, 2, 2, 2])  # before, after (changed!), then stable
    loaded = []

    def fake_once(select, owner):
        n = 1 if not loaded else 2
        loaded.append(n)
        return {"runs": {f"k{i}": {} for i in range(n)}}

    monkeypatch.setattr(store, "_load_state_once", fake_once)
    state = store.load_state(lambda t, c, f, o: _rows(next(counts)), OWNER)
    assert len(loaded) == 2 and len(state["runs"]) == 2


def test_load_state_retries_a_torn_read_with_dangling_reference(monkeypatch):
    attempts = []

    def fake_once(select, owner):
        attempts.append(1)
        if len(attempts) == 1:
            raise KeyError("run committed after its table was read")
        return {"runs": {"k0": {}}}

    monkeypatch.setattr(store, "_load_state_once", fake_once)
    assert store.load_state(lambda *a: _rows(1), OWNER) == {"runs": {"k0": {}}}


def test_load_state_gives_up_with_a_clear_error(monkeypatch):
    n = iter(range(100))
    monkeypatch.setattr(store, "_load_state_once", lambda s, o: {"runs": {}})
    with pytest.raises(SupabaseError, match="kept changing"):
        store.load_state(lambda *a: _rows(next(n)), OWNER)
