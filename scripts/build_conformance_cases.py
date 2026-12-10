"""Build conformance/cases.v1.json: language-independent cases for every evaluation engine.

The Python engine is the reference. Any engine (e.g. the planned TypeScript Edge Function)
must reproduce every "expected" value exactly before it may write to a live database.
Usage:  .venv\\Scripts\\python scripts\\build_conformance_cases.py          (rewrite the file)
        .venv\\Scripts\\python scripts\\build_conformance_cases.py --check  (exit 1 if out of date)
tests/test_conformance.py runs --check, so a rule change cannot silently diverge: the fixture
diff must be reviewed and committed together with the code change.
Fictional data only; uses the public illustrative config (same rules as the private one).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from career_intel import dedup, ranking  # noqa: E402
from career_intel.config import load_config  # noqa: E402
from career_intel.decision import evaluate  # noqa: E402
from career_intel.ingest import ingest_batch  # noqa: E402
from career_intel.mock import batch, consistent, gate, job, salary, scores  # noqa: E402
from career_intel.repository import Repository  # noqa: E402
from career_intel.scoring import format_score  # noqa: E402

OUT = ROOT / "conformance" / "cases.v1.json"
CONFIG = "config/preferences.example.json"


def _s(v):
    return None if v is None else str(v)


def evaluation_cases(cfg) -> list[dict]:
    g = job(0)["gates"]
    defs = {
        "all strong -> qualified": job(1),
        "exactly 90 -> rejected (strict >90)": job(2, scores=scores(**{d: 90 for d in
            ("experience", "hard_skills", "responsibilities", "seniority", "tools", "education")})),
        "90.01 -> qualified": job(3, scores=scores(experience=90, hard_skills=90, responsibilities=90,
                                                   seniority=90, tools=90, education=90.2)),
        "90.004 -> qualified, displayed truncated": job(4, scores=scores(
            experience=90, hard_skills=90, responsibilities=90, seniority=90, tools=90, education=90.08)),
        "not applicable dimension renormalised": job(5, scores=scores(education="na", experience=88)),
        "missing score is not 'not applicable'": job(6, scores={**scores(), "tools": {
            "score": None, "evidence": [], "explanation": "No evidence."}}),
        "German required -> language gate fails": job(7, required_languages=["en", "de"]),
        "language label 'English and German'": job(8, required_languages=["English and German"]),
        "geography unknown -> review": job(9, gates={**g, "geography": gate("unknown", None)}),
        "authorization fails -> rejected": job(10, gates={**g, "authorization": gate("fail")}),
        "mandatory qualification unknown -> review": job(11, gates={
            **g, "mandatory_qualifications": gate("unknown", None)}),
        "pay unknown -> review": job(12, salary=salary(kind="unknown")),
        "estimate medium confidence -> qualified": job(13, salary=salary(kind="estimated",
                                                                          confidence="medium")),
        "estimate low confidence -> review": job(14, salary=salary(kind="estimated", confidence="low")),
        "disclosed below target -> rejected": job(15, salary=salary(minimum=2000, maximum=2500)),
        "annual pay normalised": job(16, salary=salary(minimum=60000, maximum=72000, period="year")),
        "hourly with weekly hours": job(17, salary=salary(minimum=50, maximum=60, period="hour",
                                                          weekly_hours=20)),
        "hourly without hours -> unknown": job(18, salary=salary(minimum=50, maximum=60, period="hour")),
        "EUR with FX provenance": job(19, salary=salary(currency="EUR", fx_rate=1.08,
                                                        fx_rate_source="ECB reference rate",
                                                        fx_rate_date="2026-12-08")),
        "EUR without FX provenance -> not converted": job(20, salary=salary(currency="EUR")),
        "expired -> archived": job(21, availability="expired"),
        "Brazil domestic-only employer": job(22, employer_region="brazil",
                                             remote_scope={"type": "countries", "countries": ["BR"]}),
        "US-only scope although agent passed geography": job(23, remote_scope={
            "type": "countries", "countries": ["US"]}),
        "employer region does not change the score (eu)": job(24, employer_region="eu"),
        "employer region does not change the score (brazil)": job(25, employer_region="brazil"),
    }
    out = []
    for name, j in defs.items():
        ev = evaluate(j, cfg)
        out.append({
            "name": name, "job": j,
            "expected": {
                "decision": ev.decision, "total": _s(ev.total), "total_display": format_score(ev.total),
                "gates": ev.gates, "pay_status": ev.pay.status,
                "pay_monthly_usd_min": _s(ev.pay.monthly_usd_min),
                "pay_monthly_usd_max": _s(ev.pay.monthly_usd_max),
                "unknown_dimensions": list(ev.score.unknown),
                "not_applicable_dimensions": list(ev.score.not_applicable),
            },
            "advisory": {"reasons": ev.reasons, "server_overrides": ev.server_overrides},
        })
    return out


def dedup_cases() -> dict:
    urls = ["https://Jobs.Example.com/Role/123/?utm_source=x&utm_medium=y#apply",
            "https://jobs.example.com/role/123", "http://jobs.example.com/role/123/",
            "https://boards.example.com/acme/jobs/9?gh_src=abc&lever-source=li&ref=keep",
            "https://jobs.example.com/a?b=2&a=1"]
    ats = [{"company": "Acme, Inc.", "ats_provider": "Greenhouse", "ats_id": "4021"},
           {"company": "ACME", "ats_provider": "greenhouse", "ats_id": "4021"},
           {"company": "Acme", "ats_provider": None, "ats_id": "4021"},
           {"company": "Ação Ltda", "ats_provider": "lever", "ats_id": "x-1"}]
    fuzzy = [{"company": "Acme, Inc.", "title": "Head of SEO", "location": "Remote — Americas"},
             {"company": "ACME", "title": "head of seo ", "location": "remote - americas"}]
    return {
        "canonical_url": [{"input": u, "expected": dedup.canonical_url(u)} for u in urls],
        "ats_key": [{"input": a, "expected": dedup.ats_key(a)} for a in ats],
        "fuzzy_key": [{"input": f, "expected": dedup.fuzzy_key(f)} for f in fuzzy],
    }


def ranking_case() -> dict:
    cols = ("id", "seniority_level", "employer_region", "score", "pay_confidence", "published_date")
    table = [("a", "manager", "us", "95", "high", "2026-12-01"),
             ("b", "director", "brazil", "92", "high", "2026-12-01"),
             ("c", "director", "eu", "91", "medium", "2026-12-02"),
             ("d", "vp", "latam", "93", None, None),
             ("e", "manager", "us", "95", "high", "2026-12-03"),
             ("f", "executive", "unknown", None, "low", "2026-11-20"),
             ("g", "senior_ic", "uk", "99", "high", "2026-12-04")]
    rows = [dict(zip(cols, t, strict=True)) for t in table]
    rows[3]["first_seen_at"] = "2026-12-05T00:00:00Z"
    return {"rows": rows, "expected_order": [r["id"] for r in ranking.rank([dict(r) for r in rows])]}


def batch_cases(cfg) -> list[dict]:
    out = []
    for name in ("batch_mock_001.json", "batch_mock_002.json", "batch_invalid.json"):
        raw = (ROOT / "samples" / name).read_text(encoding="utf-8")
        repo = Repository(None)
        res = ingest_batch(raw, repo, cfg)
        decisions = sorted([repo.jobs()[e["job_id"]]["title"], e["decision"], e["overall_score"]]
                           for e in repo.state["evaluations"])
        out.append({"name": f"{name} into an empty store", "batch_file": f"samples/{name}",
                    "expected": {"status": res.status, "accepted": res.accepted, "new_jobs": res.new_jobs,
                                 "duplicates": res.duplicates, "rejected": res.rejected,
                                 "quarantined": res.quarantined, "item_errors": len(res.errors),
                                 "evaluations": decisions}})
    # rediscovery and a manual stage
    repo = Repository(None)
    ingest_batch(json.dumps(batch([consistent(job(1), cfg)], run_id="c1")), repo, cfg)
    (jid,) = repo.jobs()
    repo.user_set_stage(jid, "Applied")
    later = batch([consistent(job(1, availability="expired", discovered_at="2026-12-10T08:00:00Z"), cfg)],
                  run_id="c2")
    res = ingest_batch(json.dumps(later), repo, cfg)
    out.append({"name": "rediscovered as expired: manual stage kept, history appended",
                "steps": ["evaluate job(1) in run c1", "user sets stage Applied", "batch below"],
                "batch": later,
                "expected": {"duplicates": res.duplicates, "new_jobs": res.new_jobs,
                             "stage": repo.get_application(jid)["stage"],
                             "evaluations_for_job": len(repo.evaluations_for(jid)),
                             "latest_decision": repo.latest_evaluation(jid)["decision"]}})
    return out


def build() -> dict:
    cfg = load_config(ROOT / CONFIG)
    return {"format": "career-intelligence-conformance-1",
            "about": "Reference results of the Python engine. Every engine must match 'expected' "
                     "exactly (decimals compared as strings); 'advisory' texts may differ.",
            "config": CONFIG, "config_version": cfg.version,
            "evaluation": evaluation_cases(cfg), "dedup": dedup_cases(),
            "ranking": ranking_case(), "ingest": batch_cases(cfg)}


def render() -> str:
    return json.dumps(build(), ensure_ascii=False, indent=1, sort_keys=False) + "\n"


def main(argv: list[str]) -> int:
    text = render()
    if "--check" in argv:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print("conformance/cases.v1.json is out of date: the engine's results changed. Review the "
                  "difference, then run scripts/build_conformance_cases.py and commit both together.")
            return 1
        print("conformance cases up to date")
        return 0
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
