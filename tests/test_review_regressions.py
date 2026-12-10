"""Regression tests for the independent code review (2026-12-10). One test per finding."""

from datetime import UTC, datetime, timedelta

from career_intel import compensation as comp
from career_intel import dedup
from career_intel.decision import evaluate
from career_intel.ingest import ingest_batch
from career_intel.mock import batch, consistent, job, salary, scores
from career_intel.ranking import rank, seniority_level
from career_intel.repository import Repository
from career_intel.scoring import format_score
from career_intel.validation import validate_batch
from career_intel.views import export_rows

ALL = ("experience", "hard_skills", "responsibilities", "seniority", "tools", "education")


def ok(cfg, *jobs_, run_id="run-1"):
    return batch([consistent(j, cfg) for j in jobs_], run_id=run_id)


# F1 — same URL, different ATS requisition must not merge; ats_key stays in sync
def test_f1_same_url_different_ats_id_not_merged(cfg, repo):
    url = "https://careers.example.com/open-roles"
    a = job(1, company="Acme", ats_provider="greenhouse", ats_id="111", original_url=url)
    b = job(1, company="Acme", ats_provider="greenhouse", ats_id="222", original_url=url,
            title="Director of SEO")
    r = ingest_batch(ok(cfg, a, b), repo, cfg)
    assert (r.new_jobs, r.duplicates) == (2, 0)
    assert {j["ats_id"] for j in repo.jobs().values()} == {"111", "222"}


def test_f1_ats_id_appearing_later_updates_key(cfg, repo):
    url = "https://jobs.example.com/acme/seo"
    ingest_batch(ok(cfg, job(1, company="Acme", original_url=url), run_id="r1"), repo, cfg)
    later = job(1, company="Acme", original_url=url, ats_provider="lever", ats_id="L-9",
                discovered_at="2026-12-10T11:00:00Z", evaluated_at="2026-12-10T11:05:00Z")
    ingest_batch(ok(cfg, later, run_id="r2"), repo, cfg)
    moved = job(1, company="Acme", original_url="https://jobs.example.com/acme/seo-new",
                ats_provider="lever", ats_id="L-9", discovered_at="2026-12-11T11:00:00Z",
                evaluated_at="2026-12-11T11:05:00Z")
    ingest_batch(ok(cfg, moved, run_id="r3"), repo, cfg)
    (only,) = repo.jobs().values()
    assert only["ats_key"] == dedup.ats_key(later)
    assert len(repo.evaluations_for(only["id"])) == 3


# F2 — FX requires rate + source + date; agent USD figures are never trusted
def test_f2_agent_usd_values_not_trusted(cfg):
    s = salary(currency="BRL", minimum=1000, maximum=1500, fx_rate_source="trust me",
               monthly_usd_min=5000, monthly_usd_max=6000)
    assert comp.assess_pay(s, cfg).status == comp.UNKNOWN


def test_f2_fx_needs_source_and_date(cfg):
    base = salary(currency="BRL", minimum=20000, maximum=25000)
    assert comp.assess_pay(dict(base, fx_rate=1.0), cfg).status == comp.UNKNOWN
    assert comp.assess_pay(dict(base, fx_rate=1.0, fx_rate_source="x"), cfg).status == comp.UNKNOWN
    full = dict(base, fx_rate=0.18, fx_rate_source="Central bank", fx_rate_date="2026-12-09")
    assert comp.assess_pay(full, cfg).status == comp.MEETS


def test_f2_null_currency_and_daily_rate_unknown(cfg):
    assert comp.assess_pay(salary(currency=None), cfg).status == comp.UNKNOWN
    assert comp.assess_pay(salary(period="day", minimum=500, maximum=600), cfg).status == comp.UNKNOWN


# F3 — missing/blank evidence can never produce "qualified"
def test_f3_scores_without_evidence_go_to_review(cfg):
    s = scores(**{d: 100 for d in ALL})
    for item in s.values():
        item["evidence"] = []
    ev = evaluate(job(scores=s), cfg)
    assert ev.decision == "review"
    assert any("without evidence" in r for r in ev.reasons)


def test_f3_blank_gate_evidence_rejected_by_validation(cfg):
    j = consistent(job(1), cfg)
    j["gates"]["geography"] = {"status": "pass", "evidence": "   ", "source_url": None}
    assert 0 in validate_batch(batch([j]), cfg).item_errors


def test_f3_pay_without_evidence_is_review(cfg):
    disclosed = salary(evidence=None)
    assert comp.assess_pay(disclosed, cfg).status == comp.UNSUPPORTED
    assert evaluate(job(salary=disclosed), cfg).decision == "review"
    with_source = salary(evidence=None, source_url="https://jobs.example.com/x")
    assert comp.assess_pay(with_source, cfg).status == comp.MEETS


def test_f3_estimate_needs_quote_and_source(cfg):
    blank = salary(kind="estimated", confidence="medium", evidence=" ")
    no_src = salary(kind="estimated", confidence="high", source_url=None)
    assert comp.assess_pay(blank, cfg).status == comp.UNSUPPORTED
    assert comp.assess_pay(no_src, cfg).status == comp.UNSUPPORTED


def test_f3_estimate_below_target_is_review_not_rejected(cfg):
    est = salary(kind="estimated", confidence="high", minimum=2000, maximum=2500)
    assert evaluate(job(salary=est), cfg).decision == "review"


# F4 — not_applicable cannot inflate the score
def test_f4_na_limited_to_tools_and_education(cfg):
    inflated = scores(seniority=91, **{d: "na" for d in ALL if d != "seniority"})
    ev = evaluate(job(scores=inflated), cfg)
    assert ev.decision == "rejected"  # core dims flagged N/A count as 0
    j = consistent(job(1, scores=scores(experience="na", hard_skills="na")), cfg)
    errors = validate_batch(batch([j]), cfg).item_errors
    assert 0 in errors and any("cannot be not_applicable" in e for e in errors[0])


def test_f4_na_requires_explanation(cfg):
    j = consistent(job(1, scores=scores(education="na")), cfg)
    j["scores"]["education"]["explanation"] = "  "
    assert 0 in validate_batch(batch([j]), cfg).item_errors


# F5 — geography: domestic-only foreign employer fails; unstructured scope -> review
def test_f5_domestic_only_outside_brazil_fails(cfg):
    j = job(domestic_only=True, employer_hq_country="US", remote_scope={"type": "unknown", "countries": []})
    assert evaluate(j, cfg).decision == "rejected"


def test_f5_unstructured_scope_goes_to_review(cfg):
    assert evaluate(job(remote_scope=None), cfg).decision == "review"
    assert evaluate(job(remote_scope={"type": "unknown", "countries": []}), cfg).decision == "review"
    assert evaluate(job(remote_scope={"type": "latam", "countries": []}), cfg).decision == "qualified"


# F6 — latest evaluation follows ingestion order, not agent timestamps
def test_f6_latest_evaluation_is_ingestion_order(cfg, repo):
    ingest_batch(ok(cfg, job(1, evaluated_at="2026-12-10T23:00:00Z"), run_id="r1"), repo, cfg)
    expired = job(1, availability="expired", evaluated_at="2026-12-10T20:00:00-05:00",
                  discovered_at="2026-12-11T01:00:00Z")
    ingest_batch(ok(cfg, expired, run_id="r2"), repo, cfg)
    (job_id,) = repo.jobs()
    assert repo.latest_evaluation(job_id)["decision"] == "archived"


# F7 — age 0 is a valid age (dashboard filter)
def test_f7_age_filter_keeps_jobs_seen_today(cfg, tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    store = tmp_path / "s.json"
    today = datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    old = (datetime.now(UTC) - timedelta(days=10)).isoformat(timespec="seconds").replace("+00:00", "Z")
    r = Repository(store)
    ingest_batch(ok(cfg, job(1, discovered_at=today, evaluated_at=today),
                    job(2, discovered_at=old, evaluated_at=old)), r, cfg)
    monkeypatch.setenv("CI_STORE_PATH", str(store))

    def page(root):
        import importlib
        import sys
        sys.path.insert(0, root)
        importlib.import_module("dashboard.app").page_jobs()

    from pathlib import Path
    at = AppTest.from_function(page, args=(str(Path(__file__).parent.parent),), default_timeout=60).run()
    at.number_input[0].set_value(1).run()
    assert not at.exception
    assert any("1 of 2 jobs" in c.value for c in at.caption)


# F8 — counters roll back with the store when an item fails mid-way
def test_f8_counters_rolled_back(cfg, repo, monkeypatch):
    real = repo.add_evaluation

    def boom(ev):
        raise RuntimeError("disk full")

    monkeypatch.setattr(repo, "add_evaluation", boom)
    r = ingest_batch(ok(cfg, job(1)), repo, cfg)
    assert (r.new_jobs, r.accepted, r.duplicates, r.rejected) == (0, 0, 0, 1)
    assert not repo.jobs()
    monkeypatch.setattr(repo, "add_evaluation", real)


# F9 — URL canonicalisation keeps identifying parts
def test_f9_hash_routes_and_generic_params_kept(cfg):
    assert dedup.canonical_url("https://x.example.com/#/job/1") != \
        dedup.canonical_url("https://x.example.com/#/job/2")
    assert dedup.canonical_url("https://x.example.com/job?source=123") != \
        dedup.canonical_url("https://x.example.com/job?source=456")
    assert dedup.canonical_url("https://x.example.com/job#apply") == \
        dedup.canonical_url("https://x.example.com/job")


def test_f9_suffix_only_company_names_do_not_collide():
    a = dedup.ats_key({"ats_id": "1", "company": "Inc."})
    b = dedup.ats_key({"ats_id": "1", "company": "LLC"})
    assert a != b


# F12 — language labels
def test_f12_language_labels(cfg):
    assert evaluate(job(required_languages=["English (C1)", "Fluent Spanish"]), cfg).decision == "qualified"
    assert evaluate(job(required_languages=["English and German"]), cfg).decision == "rejected"
    assert evaluate(job(required_languages=["Klingon"]), cfg).decision == "review"


# F13 — "unknown" after "active" is not evidence of activity
def test_f13_active_then_unknown_goes_to_review(cfg, repo):
    ingest_batch(ok(cfg, job(1), run_id="r1"), repo, cfg)
    again = job(1, availability="unknown", discovered_at="2026-12-10T11:00:00Z",
                evaluated_at="2026-12-10T11:05:00Z")
    ingest_batch(ok(cfg, again, run_id="r2"), repo, cfg)
    (job_id,) = repo.jobs()
    assert repo.latest_evaluation(job_id)["decision"] == "review"


# F14 — editing notes alone does not lock the stage
def test_f14_notes_only_edit_keeps_stage_automatic(cfg, repo):
    ingest_batch(ok(cfg, job(1), run_id="r1"), repo, cfg)
    (job_id,) = repo.jobs()
    repo.user_set_stage(job_id, "New", notes="Looks interesting")
    assert not repo.get_application(job_id)["stage_set_manually"]
    expired = job(1, availability="expired", discovered_at="2026-12-10T11:00:00Z",
                  evaluated_at="2026-12-10T11:05:00Z")
    ingest_batch(ok(cfg, expired, run_id="r2"), repo, cfg)
    app = repo.get_application(job_id)
    assert app["stage"] == "Archived" and app["notes"] == "Looks interesting"


# F15 — undated jobs rank after dated ones; VP/executive tiers
def test_f15_undated_ranks_last():
    base = {"employer_region": "us", "seniority_level": "manager", "score": "95",
            "pay_confidence": "high"}
    ranked = rank([dict(base, published_date=None, first_seen_at=None),
                   dict(base, published_date="2026-12-01")])
    assert ranked[0]["published_date"] == "2026-12-01"


def test_vp_and_executive_rank_above_director():
    assert seniority_level({"title": "VP of Marketing"}) == "vp"
    assert seniority_level({"title": "Chief Marketing Officer"}) == "executive"
    assert seniority_level({"title": "CRO Manager"}) == "manager"  # CRO = conversion optimisation
    rows = [{"seniority_level": s, "employer_region": "us", "score": "95"}
            for s in ("director", "vp", "executive")]
    assert [r["seniority_level"] for r in rank(rows)] == ["executive", "vp", "director"]


# Item 9 — display near 90 matches the decision
def test_display_near_threshold_matches_decision(cfg):
    s = scores(education=90.01, **{d: 90 for d in ALL if d != "education"})  # 90.0005
    ev = evaluate(job(scores=s), cfg)
    assert ev.decision == "qualified"
    assert format_score(ev.total) == "90.0005"
    assert "90.0005 > 90" in ev.reasons[-1]


# Nit — JSON export is not CSV-escaped
def test_json_export_not_csv_escaped():
    row = {"title": "-Growth Lead", "sources": ["A"]}
    assert export_rows([row], for_csv=False)[0]["title"] == "-Growth Lead"
    assert export_rows([row], for_csv=True)[0]["title"] == "'-Growth Lead"


# Spec — employer nationality never changes the fit score
def test_employer_region_never_affects_score(cfg):
    totals = {evaluate(job(employer_region=r), cfg).total for r in ("us", "eu", "brazil", "other")}
    assert len(totals) == 1



def test_relative_preferences_path_resolves_from_project_root(monkeypatch, tmp_path):
    # A relative CI_PREFERENCES_PATH (as written in .env) must not depend on the working
    # directory, or the import script could silently score with the wrong config.
    from career_intel import config as config_mod

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CI_PREFERENCES_PATH", "config/preferences.example.json")
    assert config_mod.load_config().version == "example-1.0"
