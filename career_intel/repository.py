"""Local storage that mirrors the future Supabase semantics.

- Evaluations are append-only (no update/delete API exists).
- A manually chosen application stage is never overwritten by ingestion.
- Runs are keyed by run_id for idempotency.
- Writes are atomic: the whole state is written to a temp file and swapped in.

Swap this class for a Supabase-backed implementation in milestone 4; the ingest
pipeline and dashboard only use the methods below.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

STAGES = ("New", "Saved", "Applied", "Interview", "Offer", "Rejected", "Archived")
# Marker in an evaluation's server_overrides: the sighting was older than the newest one
# already known. It is kept for history and source attribution only (owner rule, 2026-12-11).
OLDER_SIGHTING = "older_sighting"


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _empty() -> dict:
    return {
        "store_version": 1,
        "runs": {},
        "jobs": {},
        "evaluations": [],
        "job_sources": [],
        "sources": {},
        "applications": {},
        "quarantine": [],
        "audit": [],
    }


class Repository:
    """In-memory when ``path`` is None, otherwise persisted to a JSON file."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.state = _empty()
        if self.path and self.path.exists():
            with self.path.open(encoding="utf-8") as fh:
                loaded = json.load(fh)
            self.state.update(loaded)

    # ---- transactions -------------------------------------------------
    def snapshot(self) -> dict:
        return copy.deepcopy(self.state)

    def restore(self, snap: dict) -> None:
        self.state = snap

    def commit(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".store-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.state, fh, ensure_ascii=False, indent=1, default=str)
            for attempt in range(5):  # Windows: the target may be briefly locked by a reader
                try:
                    os.replace(tmp, self.path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.2)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    # ---- runs -----------------------------------------------------------
    def get_run(self, run_id: str) -> dict | None:
        return self.state["runs"].get(run_id)

    def save_run(self, run: dict) -> None:
        self.state["runs"][run["run_id"]] = run

    def runs(self) -> list[dict]:
        return sorted(self.state["runs"].values(), key=lambda r: r.get("ingested_at", ""))

    # ---- jobs -----------------------------------------------------------
    def jobs(self) -> dict[str, dict]:
        return self.state["jobs"]

    def get_job(self, job_id: str) -> dict | None:
        return self.state["jobs"].get(job_id)

    def find_job(self, ats_key: str | None, canonical_url: str) -> dict | None:
        for job in self.state["jobs"].values():
            if ats_key and job.get("ats_key") == ats_key:
                return job
        for job in self.state["jobs"].values():
            if job["canonical_url"] != canonical_url:
                continue
            # Same URL but a different, known ATS requisition: a distinct job (e.g. a generic
            # careers page URL). Never merge those.
            if ats_key and job.get("ats_key") and job["ats_key"] != ats_key:
                continue
            return job
        return None

    def insert_job(self, job: dict) -> dict:
        job = dict(job, id=job.get("id") or str(uuid.uuid4()))
        self.state["jobs"][job["id"]] = job
        return job

    def set_favorite(self, job_id: str, value: bool) -> None:
        self.state["jobs"][job_id]["favorite"] = bool(value)

    # ---- evaluations (append-only) -------------------------------------
    def add_evaluation(self, evaluation: dict) -> dict:
        if self.has_evaluation(evaluation["job_id"], evaluation["run_id"]):
            raise ValueError("evaluation for this job and run already exists")
        evaluation = dict(evaluation, id=str(uuid.uuid4()), seq=len(self.state["evaluations"]))
        self.state["evaluations"].append(evaluation)
        return evaluation

    def replace_evaluation(self, evaluation: dict) -> dict:
        """Replace the evaluation of the batch being ingested (same job and run) in place,
        keeping its id and position. Only for a newer sighting in the same, uncommitted run."""
        for i, e in enumerate(self.state["evaluations"]):
            if e["job_id"] == evaluation["job_id"] and e["run_id"] == evaluation["run_id"]:
                self.state["evaluations"][i] = dict(evaluation, id=e["id"], seq=e["seq"])
                return self.state["evaluations"][i]
        raise ValueError("no evaluation for this job and run to replace")

    def has_evaluation(self, job_id: str, run_id: str) -> bool:
        return any(
            e["job_id"] == job_id and e["run_id"] == run_id for e in self.state["evaluations"]
        )

    def evaluations_for(self, job_id: str) -> list[dict]:
        evs = [e for e in self.state["evaluations"] if e["job_id"] == job_id]
        return sorted(evs, key=lambda e: e["seq"])  # ingestion order; agent timestamps are untrusted

    def latest_evaluation(self, job_id: str) -> dict | None:
        """The evaluation of the newest sighting (older sightings are history only)."""
        evs = self.evaluations_for(job_id)
        current = [e for e in evs if OLDER_SIGHTING not in (e.get("server_overrides") or [])]
        return (current or evs)[-1] if evs else None

    # ---- sources ----------------------------------------------------------
    def link_source(self, job_id: str, source: dict, run_id: str, at: str) -> bool:
        for link in self.state["job_sources"]:
            if (link["job_id"], link["name"], link["url"]) == (job_id, source["name"], source["url"]):
                return False
        self.state["job_sources"].append(
            {"job_id": job_id, "name": source["name"], "type": source["type"],
             "url": source["url"], "run_id": run_id, "discovered_at": at}
        )
        reg = self.state["sources"].setdefault(
            source["name"], {"name": source["name"], "type": source["type"], "checks": []}
        )
        if reg.get("type") is None:
            reg["type"] = source["type"]
        return True

    def sources_for(self, job_id: str) -> list[dict]:
        return [s for s in self.state["job_sources"] if s["job_id"] == job_id]

    def record_source_check(self, check: dict, run_id: str, at: str) -> None:
        reg = self.state["sources"].setdefault(
            check["name"], {"name": check["name"], "type": None, "checks": []}
        )
        reg["url"] = check["url"]
        reg["last_checked_at"] = at
        if check["status"] == "success":
            reg["last_success_at"] = at
        reg["checks"].append(
            {"run_id": run_id, "status": check["status"], "note": check["note"], "at": at}
        )

    # ---- applications --------------------------------------------------
    def get_application(self, job_id: str) -> dict | None:
        return self.state["applications"].get(job_id)

    def ensure_application(self, job_id: str, stage: str, at: str) -> dict:
        app = self.state["applications"].get(job_id)
        if app is None:
            app = {"job_id": job_id, "stage": stage, "stage_set_manually": False,
                   "notes": "", "updated_at": at, "applied_at": None,
                   "history": [{"stage": stage, "at": at, "by": "system"}]}
            self.state["applications"][job_id] = app
        return app

    def system_set_stage(self, job_id: str, stage: str, at: str) -> bool:
        """Automatic stage change; refused when the user chose the stage manually."""
        app = self.ensure_application(job_id, stage, at)
        if app["stage_set_manually"] or app["stage"] == stage:
            return False
        app.update(stage=stage, updated_at=at)
        app["history"].append({"stage": stage, "at": at, "by": "system"})
        return True

    def user_set_stage(self, job_id: str, stage: str, notes: str | None = None) -> None:
        if stage not in STAGES:
            raise ValueError(f"unknown stage {stage!r}")
        if job_id not in self.state["jobs"]:
            raise KeyError(job_id)
        at = utcnow()
        app = self.ensure_application(job_id, "New", at)
        if app["stage"] != stage:  # only a real stage change locks the stage as manual
            app["history"].append({"stage": stage, "at": at, "by": "user"})
            app.update(stage=stage, stage_set_manually=True)
            if stage == "Applied" and not app.get("applied_at"):
                app["applied_at"] = at
        if notes is not None:
            app["notes"] = notes
        app["updated_at"] = at

    # ---- quarantine & audit -----------------------------------------------
    def add_quarantine(self, entry: dict) -> None:
        self.state["quarantine"].append(entry)

    def quarantine(self) -> list[dict]:
        return self.state["quarantine"]

    def add_audit(self, entry: dict) -> None:
        self.state["audit"].append(entry)
