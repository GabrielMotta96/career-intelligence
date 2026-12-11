"""Ingestion pipeline: validate -> recompute -> deduplicate -> persist (idempotent).

Used today by the dashboard's manual JSON import and scripts/seed_mock.py. The same
function is the core of the future restricted remote ingestion endpoint/MCP tool.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from . import dedup
from .config import Config
from .decision import evaluate
from .repository import OLDER_SIGHTING, Repository, utcnow
from .scoring import num_text, scores_conflict, truncate
from .validation import BatchRejected, parse_batch, validate_batch

DESCRIPTIVE_FIELDS = (
    "title", "company", "recruiter", "original_url", "ats_id", "ats_provider", "location",
    "employment_type", "seniority", "seniority_level", "area", "description", "published_date",
    "required_languages", "employer_hq_country", "employer_region", "domestic_only",
    "remote_scope", "timezone_requirement", "engagement_type", "availability_evidence",
)


@dataclass
class IngestResult:
    run_id: str | None
    status: str
    accepted: int = 0
    new_jobs: int = 0
    duplicates: int = 0
    rejected: int = 0
    quarantined: int = 0
    persisted_ids: list[str] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    replayed: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _fingerprint(batch: dict) -> str:
    return hashlib.sha256(
        json.dumps(batch, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value.upper().replace("Z", "+00:00"))  # RFC 3339 allows "t"/"z"
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _later(current: str | None, incoming: str) -> str:
    """last_seen_at never moves backwards (an older rediscovery must not undo it)."""
    if current and _ts(current) >= _ts(incoming):
        return current
    return incoming


def _merge_availability(previous: str | None, incoming: str) -> str:
    # "unknown" is not evidence of expiry, so a known-expired job stays expired. It is not
    # evidence of activity either, so a previously active job becomes unknown (-> review).
    if incoming == "unknown" and previous == "expired":
        return previous
    return incoming


def is_newer_sighting(job: dict, raw_job: dict) -> bool:
    """True when this sighting is strictly newer than the newest one already recorded."""
    seen = job.get("last_seen_at")
    return not seen or _ts(raw_job["discovered_at"]) > _ts(seen)


def is_older_sighting(job: dict, raw_job: dict) -> bool:
    """True when this sighting is strictly older than the newest one already recorded."""
    seen = job.get("last_seen_at")
    return bool(seen) and _ts(raw_job["discovered_at"]) < _ts(seen)


def _evaluation_row(job_id: str, raw_job: dict, batch: dict, config: Config, ev, now: str,
                    extra_reasons: list[str] = (), extra_overrides: list[str] = ()) -> dict:
    return {
        "job_id": job_id, "run_id": batch["run_id"],
        "profile_version": batch["profile_version"], "rubric_version": batch["rubric_version"],
        "config_version": config.version,
        "overall_score": str(ev.total) if ev.total is not None else None,
        "reported_score": raw_job["overall_score"],
        "decision": ev.decision, "reported_decision": raw_job["decision"],
        "reasons": [*extra_reasons, *ev.reasons],
        "server_overrides": [*ev.server_overrides, *extra_overrides],
        "gates": raw_job["gates"], "gate_status": ev.gates, "scores": raw_job["scores"],
        "unknown_dimensions": list(ev.score.unknown),
        "not_applicable_dimensions": list(ev.score.not_applicable),
        "salary": raw_job["salary"], "pay_status": ev.pay.status,
        "pay_monthly_usd_min": str(ev.pay.monthly_usd_min) if ev.pay.monthly_usd_min is not None else None,
        "pay_monthly_usd_max": str(ev.pay.monthly_usd_max) if ev.pay.monthly_usd_max is not None else None,
        "gaps": raw_job["gaps"], "rationale": raw_job["rationale"],
        "evaluated_at": raw_job["evaluated_at"], "ingested_at": now,
    }


def _process_job(repo: Repository, raw_job: dict, batch: dict, config: Config,
                 result: IngestResult, now: str) -> None:
    run_id = batch["run_id"]
    c_url = dedup.canonical_url(raw_job["original_url"])
    a_key = dedup.ats_key(raw_job)
    existing = repo.find_job(a_key, c_url)

    availability = _merge_availability(
        existing["availability"] if existing else None, raw_job["availability"]
    )
    # Conflict check uses the agent's own view of the listing; the stored decision uses
    # the merged availability (e.g. a known-expired job stays archived on rediscovery).
    agent_view = evaluate(raw_job, config)
    ev = evaluate(dict(raw_job, availability=availability), config)

    conflicts = []
    if scores_conflict(raw_job["overall_score"], agent_view.total):
        conflicts.append(
            f"reported score {num_text(raw_job['overall_score'])} != server score "
            f"{num_text(truncate(agent_view.total))}"
        )
    if raw_job["decision"] != agent_view.decision:
        conflicts.append(
            f"reported decision '{raw_job['decision']}' != server '{agent_view.decision}'"
        )
    if conflicts:
        repo.add_quarantine({
            "run_id": run_id, "at": now, "title": raw_job["title"],
            "company": raw_job["company"], "original_url": raw_job["original_url"],
            "reasons": conflicts + ev.reasons, "server_decision": ev.decision,
            "server_score": str(ev.total) if ev.total is not None else None, "item": raw_job,
        })
        result.quarantined += 1
        return

    same_run = False
    if existing:
        job = existing
        if repo.has_evaluation(job["id"], run_id):
            # Same requisition twice in one batch: one evaluation per run, sources merged. The
            # newest sighting wins: a later one replaces this run's evaluation and updates the
            # job; an equal or older one only adds its sources.
            for src in raw_job["sources"]:
                repo.link_source(job["id"], src, run_id, raw_job["discovered_at"])
            result.duplicates += 1
            if not is_newer_sighting(job, raw_job):
                return
            same_run = True
        else:
            result.duplicates += 1
        if not same_run and is_older_sighting(job, raw_job):
            # The newest sighting wins: an older one is kept for history and source
            # attribution, but never changes the job's details, availability or stage.
            for src in raw_job["sources"]:
                repo.link_source(job["id"], src, run_id, raw_job["discovered_at"])
            repo.add_evaluation(_evaluation_row(
                job["id"], raw_job, batch, config, agent_view, now,
                extra_reasons=[f"Older sighting ({raw_job['discovered_at']}) than the newest known "
                               f"({job['last_seen_at']}): kept for history; job not updated"],
                extra_overrides=[OLDER_SIGHTING]))
            result.accepted += 1
            result.persisted_ids.append(job["id"])
            return
    else:
        job = repo.insert_job({
            "canonical_url": c_url, "ats_key": a_key,
            "fuzzy_key": dedup.fuzzy_key(raw_job),
            "company_norm": dedup.normalise_company(raw_job["company"]),
            "first_seen_at": raw_job["discovered_at"], "favorite": False,
            "availability": availability, "expired_at": None,
        })
        possible = [
            j["id"] for j in repo.jobs().values()
            if j["id"] != job["id"] and j.get("fuzzy_key") == job["fuzzy_key"]
        ]
        job["possible_duplicate_of"] = possible
        result.new_jobs += 1

    for name in DESCRIPTIVE_FIELDS:
        if name in raw_job:
            job[name] = raw_job[name]
    if a_key:
        job["ats_key"] = a_key  # keep the stable key in sync when an ATS id appears
    job["last_seen_at"] = _later(job.get("last_seen_at"), raw_job["discovered_at"])
    if availability == "expired":
        if job.get("expired_at") is None:  # (also when the very first sighting is expired)
            job["expired_at"] = now
    else:
        job["expired_at"] = None  # re-posted: no longer expired
    job["availability"] = availability
    job["updated_at"] = now

    for src in raw_job["sources"]:
        repo.link_source(job["id"], src, run_id, raw_job["discovered_at"])

    if same_run:
        repo.replace_evaluation(_evaluation_row(
            job["id"], raw_job, batch, config, ev, now,
            extra_reasons=[f"Newest of several sightings in this batch ({raw_job['discovered_at']})"]))
    else:
        repo.add_evaluation(_evaluation_row(job["id"], raw_job, batch, config, ev, now))

    initial = "Archived" if ev.decision == "archived" else "New"
    app = repo.ensure_application(job["id"], initial, now)
    if ev.decision == "archived":
        repo.system_set_stage(job["id"], "Archived", now)
    elif app["stage"] == "Archived" and not app["stage_set_manually"]:
        # Re-posted: the system archived it, the listing is live again -> back to New.
        # A stage the user chose (even "Archived") is never touched.
        repo.system_set_stage(job["id"], "New", now)

    if not same_run:  # (the first sighting of this run was already counted)
        result.accepted += 1
        result.persisted_ids.append(job["id"])


def ingest_batch(raw: str | bytes | dict, repo: Repository, config: Config) -> IngestResult:
    now = utcnow()
    run_id: str | None = None
    try:
        batch = parse_batch(raw)
        run_id = batch.get("run_id") if isinstance(batch.get("run_id"), str) else None
        report = validate_batch(batch, config)
    except BatchRejected as exc:
        result = IngestResult(run_id=run_id, status="failed",
                              errors=[{"index": None, "errors": exc.errors}])
        repo.add_audit({"at": now, "run_id": run_id, "outcome": "batch_rejected",
                        "errors": exc.errors[:20]})
        repo.commit()
        return result

    fingerprint = _fingerprint(batch)
    previous = repo.get_run(run_id)
    if previous is not None:
        if previous["fingerprint"] != fingerprint:
            result = IngestResult(run_id=run_id, status="failed", errors=[{
                "index": None, "errors": ["run_id already used for a different batch"]}])
            repo.add_audit({"at": now, "run_id": run_id, "outcome": "run_id_conflict"})
            repo.commit()
            return result
        replay = IngestResult(**previous["result"])
        replay.replayed = True
        return replay

    result = IngestResult(run_id=run_id, status="success")
    for i, raw_job in enumerate(batch["jobs"]):
        if i in report.item_errors:
            result.rejected += 1
            result.errors.append({"index": i, "title": _title(raw_job),
                                  "errors": report.item_errors[i]})
            continue
        snap, counters = repo.snapshot(), copy.deepcopy(result)
        try:
            _process_job(repo, raw_job, batch, config, result, now)
        except Exception as exc:  # isolate one bad item; never lose the others
            repo.restore(snap)
            result = counters  # roll back counters together with the store
            result.rejected += 1
            result.errors.append({"index": i, "title": _title(raw_job),
                                  "errors": [f"processing error: {type(exc).__name__}"]})

    for check in batch["source_checks"]:
        repo.record_source_check(check, run_id, batch["finished_at"])

    problems = result.rejected + result.quarantined + len(batch["errors"])
    if problems and result.accepted == 0 and batch["jobs"]:
        result.status = "failed"
    elif problems:
        result.status = "partial"

    repo.save_run({
        "run_id": run_id, "fingerprint": fingerprint, "ingested_at": now,
        "started_at": batch["started_at"], "finished_at": batch["finished_at"],
        "profile_version": batch["profile_version"], "rubric_version": batch["rubric_version"],
        "schema_version": batch["schema_version"], "discovered_count": batch["discovered_count"],
        "agent_errors": batch["errors"], "status": result.status, "result": result.to_dict(),
    })
    repo.add_audit({"at": now, "run_id": run_id, "outcome": result.status,
                    "accepted": result.accepted, "rejected": result.rejected,
                    "quarantined": result.quarantined})
    repo.commit()
    return result


def _title(job) -> str | None:
    return job.get("title") if isinstance(job, dict) and isinstance(job.get("title"), str) else None
