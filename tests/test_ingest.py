import json
from pathlib import Path

import pytest

from career_intel import ingest as ingest_mod
from career_intel import views
from career_intel.ingest import ingest_batch
from career_intel.mock import batch, consistent, job, salary, scores
from career_intel.repository import Repository

ROOT = Path(__file__).resolve().parent.parent


def ok(cfg, *jobs_, run_id="run-1", **kw):
    return batch([consistent(j, cfg) for j in jobs_], run_id=run_id, **kw)


def test_basic_ingest(cfg, repo):
    r = ingest_batch(ok(cfg, job(1), job(2)), repo, cfg)
    assert (r.status, r.accepted, r.new_jobs, r.rejected) == ("success", 2, 2, 0)
    assert len(repo.jobs()) == 2


def test_repeat_run_is_idempotent(cfg, repo):
    b = ok(cfg, job(1), job(2))
    first = ingest_batch(b, repo, cfg)
    state = json.dumps(repo.state, sort_keys=True)
    again = ingest_batch(json.dumps(b), repo, cfg)
    assert again.replayed and again.accepted == first.accepted
    assert json.dumps(repo.state, sort_keys=True) == state


def test_run_id_reuse_with_different_content_rejected(cfg, repo):
    ingest_batch(ok(cfg, job(1)), repo, cfg)
    r = ingest_batch(ok(cfg, job(2)), repo, cfg)
    assert r.status == "failed" and len(repo.jobs()) == 1


def test_whole_batch_rejected_leaves_no_jobs(cfg, repo):
    b = ok(cfg, job(1))
    b["discovered_count"] = -1
    r = ingest_batch(b, repo, cfg)
    assert r.status == "failed" and not repo.jobs()
    assert repo.state["audit"][-1]["outcome"] == "batch_rejected"
    # a corrected batch with the same run_id can still be ingested afterwards
    assert ingest_batch(ok(cfg, job(1)), repo, cfg).accepted == 1


def test_partial_failure_keeps_good_items(cfg, repo):
    b = ok(cfg, job(1), job(2), job(3))
    b["jobs"][1]["original_url"] = "javascript:alert(1)"
    r = ingest_batch(b, repo, cfg)
    assert (r.status, r.accepted, r.rejected) == ("partial", 2, 1)
    assert r.errors[0]["index"] == 1


def test_processing_exception_is_rolled_back_per_item(cfg, repo, monkeypatch):
    real = ingest_mod.evaluate
    calls = {"n": 0}

    def flaky(job_dict, config):
        calls["n"] += 1
        if job_dict["company"].endswith(" 2"):
            raise RuntimeError("boom")
        return real(job_dict, config)

    monkeypatch.setattr(ingest_mod, "evaluate", flaky)
    r = ingest_batch(ok(cfg, job(1), job(2), job(3)), repo, cfg)
    assert (r.accepted, r.rejected) == (2, 1)
    assert len(repo.jobs()) == 2
    assert len(repo.state["evaluations"]) == 2


def test_score_conflict_is_quarantined(cfg, repo):
    j = consistent(job(1, scores=scores(experience=60)), cfg)
    j["overall_score"] = 95.0
    j["decision"] = "qualified"
    r = ingest_batch(batch([j]), repo, cfg)
    assert r.quarantined == 1 and r.accepted == 0
    assert not repo.jobs()
    assert "reported score" in repo.quarantine()[0]["reasons"][0]


def test_decision_conflict_is_quarantined(cfg, repo):
    j = consistent(job(1, salary=salary(kind="unknown")), cfg)  # server: review
    j["decision"] = "qualified"
    assert ingest_batch(batch([j]), repo, cfg).quarantined == 1


def test_duplicate_across_sources_merges_and_keeps_history(cfg, repo):
    a = job(1, original_url="https://jobs.example.com/acme/1",
            sources=[{"name": "Board A", "type": "board", "url": "https://a.example.org/1"}])
    b = job(1, original_url="https://www.jobs.example.com/acme/1/?utm_source=b",
            sources=[{"name": "Recruiter B", "type": "recruiter", "url": "https://b.example.org/9"}],
            discovered_at="2026-12-10T11:00:00Z", evaluated_at="2026-12-10T11:05:00Z")
    ingest_batch(ok(cfg, a, run_id="r1"), repo, cfg)
    r2 = ingest_batch(ok(cfg, b, run_id="r2"), repo, cfg)
    assert r2.duplicates == 1 and r2.new_jobs == 0
    (job_id,) = repo.jobs()
    assert len(repo.evaluations_for(job_id)) == 2
    assert {s["name"] for s in repo.sources_for(job_id)} == {"Board A", "Recruiter B"}
    assert repo.get_job(job_id)["first_seen_at"] == "2026-12-09T11:00:00Z"
    assert repo.get_job(job_id)["last_seen_at"] == "2026-12-10T11:00:00Z"


def test_same_job_twice_in_one_batch(cfg, repo):
    a = job(1, original_url="https://jobs.example.com/acme/1")
    b = job(1, original_url="https://jobs.example.com/acme/1?utm_medium=x",
            sources=[{"name": "Other", "type": "search", "url": "https://s.example.org/q"}])
    r = ingest_batch(ok(cfg, a, b), repo, cfg)
    assert (r.accepted, r.duplicates, len(repo.jobs())) == (1, 1, 1)
    (job_id,) = repo.jobs()
    assert len(repo.evaluations_for(job_id)) == 1
    assert len(repo.sources_for(job_id)) == 2


def test_ats_key_matches_even_when_url_changes(cfg, repo):
    a = job(1, ats_provider="greenhouse", ats_id="777", original_url="https://x.example.com/a")
    b = job(1, ats_provider="greenhouse", ats_id="777", original_url="https://y.example.com/b")
    ingest_batch(ok(cfg, a, run_id="r1"), repo, cfg)
    ingest_batch(ok(cfg, b, run_id="r2"), repo, cfg)
    assert len(repo.jobs()) == 1


def test_same_title_different_requisition_not_merged(cfg, repo):
    a = job(1, company="Acme", original_url="https://jobs.example.com/acme/1")
    b = job(2, company="Acme", original_url="https://jobs.example.com/acme/2")
    ingest_batch(ok(cfg, a, b), repo, cfg)
    assert len(repo.jobs()) == 2
    flagged = [j for j in repo.jobs().values() if j["possible_duplicate_of"]]
    assert len(flagged) == 1  # flagged for human review, not merged


def test_manual_stage_preserved_on_rediscovery(cfg, repo):
    ingest_batch(ok(cfg, job(1), run_id="r1"), repo, cfg)
    (job_id,) = repo.jobs()
    repo.user_set_stage(job_id, "Applied", notes="Sent on 2026-12-09")
    expired = job(1, availability="expired", discovered_at="2026-12-10T11:00:00Z",
                  evaluated_at="2026-12-10T11:05:00Z")
    ingest_batch(ok(cfg, expired, run_id="r2"), repo, cfg)
    app = repo.get_application(job_id)
    assert app["stage"] == "Applied" and app["stage_set_manually"]
    assert app["applied_at"] and app["notes"] == "Sent on 2026-12-09"
    assert repo.latest_evaluation(job_id)["decision"] == "archived"


def test_expired_job_is_not_new(cfg, repo):
    ingest_batch(ok(cfg, job(1, availability="expired")), repo, cfg)
    (job_id,) = repo.jobs()
    assert repo.get_application(job_id)["stage"] == "Archived"


def test_expired_stays_expired_when_rediscovered_as_unknown(cfg, repo):
    ingest_batch(ok(cfg, job(1, availability="expired"), run_id="r1"), repo, cfg)
    again = job(1, availability="unknown", discovered_at="2026-12-10T11:00:00Z",
                evaluated_at="2026-12-10T11:05:00Z")
    r = ingest_batch(ok(cfg, again, run_id="r2"), repo, cfg)
    assert r.quarantined == 0
    (job_id,) = repo.jobs()
    assert repo.get_job(job_id)["availability"] == "expired"
    assert repo.latest_evaluation(job_id)["decision"] == "archived"
    assert repo.get_application(job_id)["stage"] == "Archived"


def test_auto_archive_when_stage_not_manual(cfg, repo):
    ingest_batch(ok(cfg, job(1), run_id="r1"), repo, cfg)
    (job_id,) = repo.jobs()
    expired = job(1, availability="expired", discovered_at="2026-12-10T11:00:00Z",
                  evaluated_at="2026-12-10T11:05:00Z")
    ingest_batch(ok(cfg, expired, run_id="r2"), repo, cfg)
    assert repo.get_application(job_id)["stage"] == "Archived"


def test_evaluations_are_append_only(cfg, repo):
    ingest_batch(ok(cfg, job(1), run_id="r1"), repo, cfg)
    (job_id,) = repo.jobs()
    with pytest.raises(ValueError):
        repo.add_evaluation({"job_id": job_id, "run_id": "r1", "evaluated_at": "x"})
    assert not hasattr(repo, "update_evaluation") and not hasattr(repo, "delete_evaluation")


def test_user_stage_validation(cfg, repo):
    ingest_batch(ok(cfg, job(1)), repo, cfg)
    (job_id,) = repo.jobs()
    with pytest.raises(ValueError):
        repo.user_set_stage(job_id, "Hired")
    with pytest.raises(KeyError):
        repo.user_set_stage("nope", "Saved")


def test_file_store_roundtrip_and_atomic_write(cfg, tmp_path):
    path = tmp_path / "store.json"
    repo = Repository(path)
    ingest_batch(ok(cfg, job(1)), repo, cfg)
    reloaded = Repository(path)
    assert len(reloaded.jobs()) == 1
    assert not list(tmp_path.glob(".store-*.tmp"))


def test_samples_end_to_end_and_source_stats_reconcile(cfg, tmp_path):
    repo = Repository(tmp_path / "s.json")
    results = [ingest_batch((ROOT / "samples" / n).read_bytes(), repo, cfg)
               for n in ("batch_mock_001.json", "batch_mock_002.json", "batch_invalid.json")]
    assert results[0].status == "partial" and results[0].quarantined == 1
    assert results[0].rejected == 1
    assert results[1].status == "success"
    assert results[2].status == "failed"

    rows = views.job_rows(repo)
    by_company = {r["company"]: r for r in rows}
    assert by_company["Fabrikam Media"]["decision"] == "rejected"           # exactly 90
    assert by_company["Tailspin Growth"]["decision"] == "qualified"         # 90.01
    assert by_company["Lumen Orbit Ltd"]["decision"] == "qualified"         # pay now disclosed
    assert by_company["Lumen Orbit Ltd"]["evaluations"] == 2
    assert by_company["Harbor Lane"]["decision"] == "archived"
    assert by_company["Bluefin Labs"]["decision"] == "review"
    assert by_company["Atlas Ridge Software"]["decision"] == "rejected"

    stats = views.source_stats(repo, rows)
    total_unique = views.unique_qualified(rows)
    per_source = sum(s["qualified"] for s in stats)
    linked = {link["job_id"] for link in repo.state["job_sources"]}
    assert per_source >= total_unique  # overlap allowed, never under-count
    assert linked == {r["id"] for r in rows}  # every job attributed to a source

    ranked = views.qualified_ranked(rows)
    assert ranked[0]["company"] == "Contoso Cloud GmbH"  # director at EU employer first
    managers = [r for r in ranked if r["seniority_level"] == "manager"]
    assert managers[-1]["company"] == "Pampa Digital Ltda"  # Brazil-domestic last in tier
