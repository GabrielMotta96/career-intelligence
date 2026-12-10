"""Read-side projections used by the dashboard (pure functions, easy to test)."""

from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal

from .ranking import rank, seniority_level
from .repository import Repository
from .sanitize import clean_text, safe_url

EXPORT_FIELDS = (
    "title", "company", "area", "seniority_level", "employer_region", "location", "score",
    "decision", "pay_status", "pay_kind", "pay_monthly_usd_min", "pay_monthly_usd_max",
    "pay_confidence", "stage", "favorite", "availability", "published_date", "first_seen_at",
    "last_seen_at", "sources", "url",
)


def job_rows(repo: Repository) -> list[dict]:
    rows = []
    for job in repo.jobs().values():
        ev = repo.latest_evaluation(job["id"])
        if ev is None:
            continue
        app = repo.get_application(job["id"]) or {}
        salary = ev["salary"]
        rows.append({
            "id": job["id"],
            "title": clean_text(job.get("title"), 300),
            "company": clean_text(job.get("company"), 200),
            "recruiter": clean_text(job.get("recruiter"), 200) or None,
            "area": clean_text(job.get("area"), 100),
            "seniority": clean_text(job.get("seniority"), 100) or None,
            "seniority_level": seniority_level(job),
            "employer_region": job.get("employer_region") or "unknown",
            "domestic_only": job.get("domestic_only"),
            "location": clean_text(job.get("location"), 200) or None,
            "score": ev["overall_score"],
            "decision": ev["decision"],
            "pay_status": ev["pay_status"],
            "pay_kind": salary.get("kind"),
            "pay_confidence": salary.get("confidence"),
            "pay_monthly_usd_min": ev.get("pay_monthly_usd_min"),
            "pay_monthly_usd_max": ev.get("pay_monthly_usd_max"),
            "stage": app.get("stage", "New"),
            "stage_set_manually": app.get("stage_set_manually", False),
            "favorite": bool(job.get("favorite")),
            "availability": job.get("availability"),
            "published_date": job.get("published_date"),
            "first_seen_at": job.get("first_seen_at"),
            "last_seen_at": job.get("last_seen_at"),
            "sources": sorted({s["name"] for s in repo.sources_for(job["id"])}),
            "url": safe_url(job.get("original_url")),
            "evaluations": len(repo.evaluations_for(job["id"])),
            "possible_duplicate_of": job.get("possible_duplicate_of") or [],
        })
    return rows


def qualified_ranked(rows: list[dict]) -> list[dict]:
    return rank([r for r in rows if r["decision"] == "qualified"])


def overview(repo: Repository, rows: list[dict]) -> dict:
    decisions = Counter(r["decision"] for r in rows)
    scores = [Decimal(r["score"]) for r in rows if r["score"] is not None]
    runs = repo.runs()
    return {
        "discovered": len(rows),
        "evaluations": len(repo.state["evaluations"]),
        "qualified": decisions.get("qualified", 0),
        "review": decisions.get("review", 0),
        "rejected": decisions.get("rejected", 0),
        "archived": decisions.get("archived", 0),
        "avg_score": (sum(scores) / len(scores)) if scores else None,
        "pay_kinds": dict(Counter(r["pay_kind"] for r in rows)),
        "quarantined": len(repo.quarantine()),
        "last_run": runs[-1] if runs else None,
        "runs": len(runs),
    }


def source_stats(repo: Repository, rows: list[dict]) -> list[dict]:
    """Per-source metrics. Multi-source jobs count for every source (totals overlap)."""
    by_id = {r["id"]: r for r in rows}
    jobs_per_source: dict[str, set[str]] = defaultdict(set)
    for link in repo.state["job_sources"]:
        jobs_per_source[link["name"]].add(link["job_id"])
    names = set(jobs_per_source) | set(repo.state["sources"])
    stats = []
    for name in sorted(names):
        ids = [i for i in jobs_per_source.get(name, set()) if i in by_id]
        sel = [by_id[i] for i in ids]
        scores = [Decimal(r["score"]) for r in sel if r["score"] is not None]
        reg = repo.state["sources"].get(name, {})
        checks = reg.get("checks", [])
        stats.append({
            "source": name,
            "type": reg.get("type"),
            "jobs": len(sel),
            "qualified": sum(r["decision"] == "qualified" for r in sel),
            "review": sum(r["decision"] == "review" for r in sel),
            "yield_pct": round(100 * sum(r["decision"] == "qualified" for r in sel) / len(sel), 1)
            if sel else None,
            "avg_score": round(float(sum(scores) / len(scores)), 2) if scores else None,
            "pay_disclosed": sum(r["pay_kind"] == "disclosed" for r in sel),
            "pay_estimated": sum(r["pay_kind"] == "estimated" for r in sel),
            "errors": sum(c["status"] in ("failed", "partial") for c in checks),
            "last_checked_at": reg.get("last_checked_at"),
            "last_success_at": reg.get("last_success_at"),
        })
    return stats


def unique_qualified(rows: list[dict]) -> int:
    return sum(r["decision"] == "qualified" for r in rows)


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value):
    # Job text is untrusted: neutralise spreadsheet formula injection.
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def export_rows(rows: list[dict], for_csv: bool = True) -> list[dict]:
    """Export projection. CSV values are neutralised against formula injection; JSON is raw."""
    out = []
    for r in rows:
        row = {k: r.get(k) for k in EXPORT_FIELDS}
        row["sources"] = "; ".join(r["sources"])
        out.append({k: _csv_safe(v) for k, v in row.items()} if for_csv else row)
    return out
