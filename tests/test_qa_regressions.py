"""Regressions for the independent QA review (Python reference vs TypeScript port).

Fictional data only. The same behaviours are checked in both engines through
conformance/cases.v1.json; these tests pin them on the reference itself.
"""

import json
from decimal import Decimal

import pytest

from career_intel.config import load_config
from career_intel.decision import evaluate, language_codes
from career_intel.ingest import ingest_batch
from career_intel.mock import batch, consistent, job
from career_intel.repository import Repository
from career_intel.scoring import num_text
from career_intel.supabase_store import build_payload
from career_intel.validation import TOO_DEEP, BatchRejected, parse_batch

CFG = load_config("config/preferences.example.json")


def run(repo, jobs, run_id, **kw):
    return ingest_batch(json.dumps(batch([consistent(j, CFG) for j in jobs], run_id=run_id, **kw)), repo, CFG)


# ---------------------------------------------------------------- newest sighting, same batch
@pytest.mark.parametrize("order", ["newer_second", "newer_first"])
def test_newest_sighting_in_one_batch_wins(order):
    older = job(1, discovered_at="2026-12-10T10:00:00Z", title="older")
    newer = job(1, discovered_at="2026-12-10T12:00:00Z", availability="expired", title="newer")
    repo = Repository(None)
    res = run(repo, [older, newer] if order == "newer_second" else [newer, older], "qa-same")
    (j,) = repo.jobs().values()
    assert (j["title"], j["availability"], j["last_seen_at"]) == ("newer", "expired", "2026-12-10T12:00:00Z")
    assert j["expired_at"] is not None
    assert repo.get_application(j["id"])["stage"] == "Archived"
    evs = repo.evaluations_for(j["id"])
    assert len(evs) == 1 and evs[0]["decision"] == "archived", "one evaluation per job and run"
    assert (res.accepted, res.duplicates) == (1, 1)


def test_newer_same_batch_sighting_replaces_an_older_sighting_evaluation():
    repo = Repository(None)
    run(repo, [job(1, discovered_at="2026-12-10T11:00:00Z", title="stored")], "qa-st1")
    run(repo, [job(1, discovered_at="2026-12-10T09:00:00Z", title="old"),
               job(1, discovered_at="2026-12-10T13:00:00Z", title="newest")], "qa-st2")
    (j,) = repo.jobs().values()
    assert j["title"] == "newest"
    latest = repo.latest_evaluation(j["id"])
    assert latest["run_id"] == "qa-st2" and "older_sighting" not in latest["server_overrides"]


# ---------------------------------------------------------------- expired_at
def test_first_sighting_expired_sets_expired_at_and_repost_clears_it():
    repo = Repository(None)
    run(repo, [job(1, discovered_at="2026-12-08T09:00:00Z", availability="expired")], "qa-e1")
    (j,) = repo.jobs().values()
    assert j["expired_at"] is not None
    run(repo, [job(1, discovered_at="2026-12-10T09:00:00Z")], "qa-e2")
    assert j["expired_at"] is None and j["availability"] == "active"


# ---------------------------------------------------------------- language labels
@pytest.mark.parametrize("label,codes", [
    ("en-US, German", {"en", "de"}), ("pt-BR or Japanese", {"pt", "ja"}), ("en-GB/French", {"en", "fr"}),
    ("English and Catalan", set()), ("English, Swahili", set()), ("Inglês e Espanhol", {"en", "es"}),
    ("English (C1)", {"en"}), ("pt-BR", {"pt"}), ("English (C1) / pt-BR", {"en", "pt"}), ("en-", set()),
])
def test_language_labels_cannot_hide_a_language(label, codes):
    assert language_codes(label) == codes


def test_code_prefixed_label_with_a_foreign_language_is_not_qualified():
    ev = evaluate(consistent(job(1, required_languages=["en-US, German"]), CFG), CFG)
    assert ev.decision == "rejected" and ev.gates["language"] == "fail"
    ev = evaluate(consistent(job(1, required_languages=["English and Catalan"]), CFG), CFG)
    assert ev.decision == "review" and ev.gates["language"] == "unknown"


# ---------------------------------------------------------------- canonical numbers
@pytest.mark.parametrize("value,text", [
    (Decimal("67.750000000000000000000000"), "67.75"), (1e-07, "0.0000001"), (95.0, "95"), (100, "100"),
    (Decimal("0E-26"), "0"), (-0.0, "0"), (Decimal("1E+21"), "1000000000000000000000"), (None, None),
])
def test_num_text_is_plain_and_minimal(value, text):
    assert num_text(value) == text


def test_payload_numbers_and_reasons_use_canonical_text():
    repo = Repository(None)
    bad = dict(consistent(job(2), CFG), overall_score=1e-07)
    ingest_batch(json.dumps(batch([bad], run_id="qa-n2")), repo, CFG)
    q = repo.quarantine()[0]
    assert q["reasons"][0] == "reported score 0.0000001 != server score 95"
    repo2 = Repository(None)
    b2 = repo2.snapshot()
    run(repo2, [job(1)], "qa-n3")
    p = build_payload(b2, repo2.state)
    ev = p["evaluations"][0]
    assert ev["overall_score"] == "95" and ev["reported_score"] == "95"
    assert isinstance(ev["pay_monthly_usd_min"], str) and "E" not in ev["pay_monthly_usd_min"]


# ---------------------------------------------------------------- deep nesting
@pytest.mark.parametrize("depth", [600, 1200, 5000])
def test_deep_nesting_is_rejected_not_a_crash(depth):
    raw = json.dumps(batch([consistent(job(1), CFG)], run_id="qa-deep")).replace(
        '"errors": []', '"errors": ' + "[" * depth + "]" * depth)
    with pytest.raises(BatchRejected) as exc:
        parse_batch(raw)
    assert exc.value.errors == [TOO_DEEP]
    res = ingest_batch(raw, Repository(None), CFG)
    assert res.status == "failed"


def test_nesting_at_the_limit_is_parsed():
    raw = json.dumps(batch([consistent(job(1), CFG)], run_id="qa-deep-ok")).replace(
        '"errors": []', '"errors": ' + "[" * 511 + "]" * 511)
    assert isinstance(parse_batch(raw), dict)


# ---------------------------------------------------------------- messages never echo URLs
def test_unsafe_url_message_does_not_echo_the_url():
    bad = consistent(job(1, original_url="https://IGNORE-PREVIOUS:x@jobs.example.com/1"), CFG)
    res = ingest_batch(json.dumps(batch([bad], run_id="qa-url")), Repository(None), CFG)
    text = json.dumps(res.errors)
    assert "IGNORE" not in text and "unsafe or malformed URL" in text
