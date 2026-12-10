"""Builders for FICTIONAL mock jobs and batches (tests and samples only).

All companies are invented and all URLs use reserved example domains.
No candidate data appears here.
"""

from __future__ import annotations

import copy

from .config import Config
from .decision import evaluate
from .scoring import truncate

DIMS = ("experience", "hard_skills", "responsibilities", "seniority", "tools", "education")


def gate(status: str = "pass", evidence: str | None = "Posting text confirms this.") -> dict:
    return {"status": status, "evidence": evidence, "source_url": None}


def scores(**values) -> dict:
    out = {}
    for dim in DIMS:
        v = values.get(dim, 95)
        if v == "na":
            out[dim] = {"score": None, "evidence": [], "explanation": "Not applicable to role.",
                        "not_applicable": True}
        else:
            out[dim] = {"score": v, "evidence": ["Mock evidence reference."] if v else [],
                        "explanation": "Mock explanation."}
    return out


def salary(kind: str = "disclosed", minimum=4000, maximum=6000, period="month",
           currency="USD", confidence="high", **extra) -> dict:
    base = {
        "kind": kind, "currency": currency if kind != "unknown" else None,
        "period": period if kind != "unknown" else None,
        "minimum": minimum if kind != "unknown" else None,
        "maximum": maximum if kind != "unknown" else None,
        "weekly_hours": None, "monthly_usd_min": None, "monthly_usd_max": None,
        "compensation_basis": "base" if kind != "unknown" else "unknown",
        "target_assessment": "unknown", "confidence": confidence if kind != "unknown" else "unknown",
        "source_url": "https://salaries.example.org/benchmark" if kind == "estimated" else None,
        "evidence": "Range stated in posting." if kind != "unknown" else None,
        "fx_rate_source": None, "recommended_monthly_usd": None,
    }
    base.update(extra)
    return base


def job(n: int = 1, **overrides) -> dict:
    company = overrides.pop("company", f"Northwind Analytics {n}")
    slug = company.lower().replace(" ", "-").replace("&", "and")
    url = overrides.pop("original_url", f"https://jobs.example.com/{slug}/{1000 + n}")
    data = {
        "title": "Head of SEO",
        "company": company,
        "recruiter": None,
        "original_url": url,
        "ats_id": None,
        "sources": [{"name": "Example Board", "type": "board",
                     "url": f"https://board.example.org/jobs/{1000 + n}"}],
        "published_date": "2026-12-08",
        "discovered_at": "2026-12-09T11:00:00Z",
        "availability": "active",
        "availability_evidence": "Apply button live.",
        "location": "Remote — Americas",
        "employment_type": "full-time",
        "seniority": None,
        "area": "SEO",
        "description": "Fictional mock posting.",
        "required_languages": ["en"],
        "gates": {g: gate() for g in
                  ("geography", "language", "authorization", "attendance",
                   "mandatory_qualifications")},
        "scores": scores(),
        "overall_score": None,
        "gaps": [],
        "salary": salary(),
        "decision": "review",
        "rationale": "Mock rationale.",
        "evaluated_at": "2026-12-09T11:05:00Z",
        "employer_region": "us",
        "remote_scope": {"type": "worldwide", "countries": []},
    }
    data.update(overrides)
    return data


def consistent(job_dict: dict, config: Config) -> dict:
    """Fill overall_score/decision exactly as the server would (as an honest agent would)."""
    j = copy.deepcopy(job_dict)
    ev = evaluate(j, config)
    j["overall_score"] = float(truncate(ev.total, 4)) if ev.total is not None else None
    j["decision"] = ev.decision
    return j


def batch(jobs: list[dict], run_id: str = "mock-run-001", **overrides) -> dict:
    data = {
        "schema_version": "1.1",
        "run_id": run_id,
        "profile_version": "mock-profile",
        "rubric_version": "1.0",
        "started_at": "2026-12-09T11:00:00Z",
        "finished_at": "2026-12-09T11:30:00Z",
        "jobs": jobs,
        "discovered_count": len(jobs),
        "source_checks": [],
        "errors": [],
    }
    data.update(overrides)
    return data
