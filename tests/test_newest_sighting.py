"""Owner rule (2026-12-11): the newest verified sighting wins; older sightings are history only."""

import copy
import json

import pytest

from career_intel.ingest import ingest_batch
from career_intel.mock import batch, consistent, job
from career_intel.repository import OLDER_SIGHTING, Repository
from career_intel.supabase_store import build_payload
from career_intel.validation import BatchRejected, parse_batch

NEW, OLD = "2026-12-10T09:00:00Z", "2026-12-08T09:00:00Z"


def _run(repo, cfg, j, run_id):
    return ingest_batch(json.dumps(batch([consistent(j, cfg)], run_id=run_id)), repo, cfg)


def _only(repo):
    (jid,) = repo.jobs()
    return jid, repo.jobs()[jid]


def test_older_expired_sighting_cannot_archive_a_live_job(cfg):
    repo = Repository()
    _run(repo, cfg, job(1, discovered_at=NEW, title="Head of SEO (current)"), "new")
    res = _run(repo, cfg, job(1, discovered_at=OLD, availability="expired", title="Old title"), "old")
    jid, j = _only(repo)
    assert res.accepted == 1 and res.duplicates == 1
    assert j["availability"] == "active" and j["title"] == "Head of SEO (current)"
    assert j["last_seen_at"] == NEW and j.get("expired_at") is None
    assert repo.get_application(jid)["stage"] == "New"
    evs = repo.evaluations_for(jid)
    assert len(evs) == 2 and OLDER_SIGHTING in evs[-1]["server_overrides"]
    assert evs[-1]["decision"] == "archived"  # what that old sighting showed, kept as history
    assert repo.latest_evaluation(jid)["run_id"] == "new"  # the current decision is unchanged
    assert {s["run_id"] for s in repo.sources_for(jid)} <= {"new", "old"}


def test_older_active_sighting_cannot_revive_an_expired_job(cfg):
    repo = Repository()
    _run(repo, cfg, job(1, discovered_at=NEW, availability="expired"), "new")
    _run(repo, cfg, job(1, discovered_at=OLD), "old")
    jid, j = _only(repo)
    assert j["availability"] == "expired"
    assert repo.get_application(jid)["stage"] == "Archived"
    assert repo.latest_evaluation(jid)["decision"] == "archived"


def test_older_sighting_keeps_new_source_attribution(cfg):
    repo = Repository()
    _run(repo, cfg, job(1, discovered_at=NEW), "new")
    other = [{"name": "Other Board", "type": "board", "url": "https://other.example.org/j/1"}]
    _run(repo, cfg, job(1, discovered_at=OLD, sources=other), "old")
    jid, _ = _only(repo)
    assert {s["name"] for s in repo.sources_for(jid)} == {"Example Board", "Other Board"}


def test_same_timestamp_counts_as_current(cfg):
    repo = Repository()
    _run(repo, cfg, job(1, discovered_at=NEW), "a")
    _run(repo, cfg, job(1, discovered_at=NEW, availability="expired"), "b")
    jid, j = _only(repo)
    assert j["availability"] == "expired" and repo.latest_evaluation(jid)["run_id"] == "b"


def test_newer_sighting_still_updates_everything(cfg):
    repo = Repository()
    _run(repo, cfg, job(1, discovered_at=OLD), "old")
    _run(repo, cfg, job(1, discovered_at=NEW, availability="expired"), "new")
    jid, j = _only(repo)
    assert j["availability"] == "expired" and j["last_seen_at"] == NEW
    assert repo.get_application(jid)["stage"] == "Archived"


def test_older_sighting_payload_changes_no_job_or_stage(cfg):
    repo = Repository()
    _run(repo, cfg, job(1, discovered_at=NEW), "new")
    before = copy.deepcopy(repo.state)
    _run(repo, cfg, job(1, discovered_at=OLD, availability="expired"), "old")
    p = build_payload(before, repo.state)
    assert p["jobs"] == [] and p["applications"] == []
    (ev,) = p["evaluations"]
    assert OLDER_SIGHTING in ev["server_overrides"]


@pytest.mark.parametrize("value", [2**53, -(2**53), 10**30])
def test_integers_beyond_the_exact_range_are_refused(value):
    with pytest.raises(BatchRejected, match="integer outside"):
        parse_batch(json.dumps({"jobs": [{"x": value}]}))


def test_largest_exact_integer_is_accepted():
    assert parse_batch(json.dumps({"n": 2**53 - 1}))["n"] == 2**53 - 1


# ---- text the database cannot store; RFC 3339 lower-case separators (review 2026-12-11) ----
@pytest.mark.parametrize("escape", ["\\u0000", "\\ud800", "\\udfff x", "a\\ude00"])
def test_nul_and_unpaired_surrogates_are_refused_cleanly(escape):
    raw = '{"run_id": "r", "note": "' + escape + '"}'
    with pytest.raises(BatchRejected, match="NUL|surrogate"):
        parse_batch(raw)


def test_a_valid_surrogate_pair_is_accepted():
    assert parse_batch('{"t": "\\ud83d\\ude00"}')["t"] == "\U0001F600"


def test_lower_case_rfc3339_timestamps_work(cfg):
    repo = Repository()
    j = job(1, discovered_at="2026-12-10t09:00:00z")
    b = batch([consistent(j, cfg)], run_id="lc", started_at="2026-12-09t11:00:00z",
              finished_at="2026-12-09t11:30:00Z")
    res = ingest_batch(json.dumps(b), repo, cfg)
    assert res.status == "success"
    _run(repo, cfg, job(1, discovered_at=OLD, availability="expired"), "old")
    (jid,) = repo.jobs()
    assert repo.jobs()[jid]["availability"] == "active"  # older sighting recognised


def test_timestamps_with_a_trailing_newline_are_refused_not_crashing(cfg):
    b = batch([consistent(job(1), cfg)], run_id="nl", finished_at="2026-12-09T11:30:00Z\n")
    assert ingest_batch(json.dumps(b), Repository(), cfg).status == "failed"
    b = batch([consistent(job(1, discovered_at="2026-12-09T11:00:00Z\n"), cfg),
               consistent(job(2), cfg)], run_id="nl2")
    res = ingest_batch(json.dumps(b), Repository(), cfg)
    assert res.status == "partial" and [e["index"] for e in res.errors] == [0]
