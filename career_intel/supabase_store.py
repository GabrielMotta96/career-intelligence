"""Supabase-backed storage that reuses the local engine unchanged.

Read side: all of the owner's rows are loaded into the same in-memory shape the local
Repository uses, so views, ranking and the dashboard work as before.

Write side:
* Ingestion (secret key, scripts/import_batch.py): the batch is processed by the normal
  engine against the loaded state; the difference is sent to ``ingest_apply`` and saved in
  ONE database transaction. If the call fails, nothing from the batch is saved.
* Dashboard (signed-in user): favorite toggles and stage changes go straight to the database
  under RLS; the in-memory copy is updated only after the database accepted the change.
"""

from __future__ import annotations

import copy
from collections.abc import Callable

from .config import Config
from .ingest import IngestResult, ingest_batch
from .repository import STAGES, Repository
from .scoring import num_text
from .supabase_client import SupabaseError

Select = Callable[[str, str, dict, str], list[dict]]

# Numeric columns are read as text so scores keep their exact value (no float rounding).
_COLUMNS = {
    "automation_runs": ("id,run_key,fingerprint,schema_version,profile_version,rubric_version,"
                        "started_at,finished_at,ingested_at,status,discovered_count,accepted,"
                        "new_jobs,duplicates,rejected,quarantined,agent_errors,item_errors",
                        "ingested_at.asc,id.asc"),
    "jobs": ("id,canonical_url,original_url,ats_provider,ats_id,ats_key,company,company_norm,"
             "fuzzy_key,title,recruiter,location,remote_scope,timezone_requirement,"
             "employment_type,engagement_type,seniority,seniority_level,employer_hq_country,"
             "employer_region,domestic_only,area,description,required_languages,published_date,"
             "availability,availability_evidence,expired_at,first_seen_at,last_seen_at,favorite,"
             "possible_duplicate_of,updated_at", "id.asc"),
    "evaluations": ("id,job_id,run_id,seq,profile_version,rubric_version,config_version,"
                    "overall_score::text,reported_score::text,decision,reported_decision,reasons,"
                    "server_overrides,gates,gate_status,scores,unknown_dimensions,"
                    "not_applicable_dimensions,salary,pay_status,pay_monthly_usd_min::text,"
                    "pay_monthly_usd_max::text,gaps,rationale,evaluated_at,ingested_at",
                    "seq.asc"),
    "sources": ("id,name,source_type,home_url,last_checked_at,last_success_at", "name.asc"),
    "source_checks": ("source_id,run_id,status,note,checked_at", "checked_at.asc,id.asc"),
    "job_sources": ("job_id,source_id,listing_url,run_id,discovered_at",
                    "discovered_at.asc,job_id.asc,source_id.asc,listing_url.asc"),
    "applications": ("job_id,stage,stage_set_manually,notes,applied_at,updated_at", "job_id.asc"),
    "application_stage_history": ("job_id,stage,changed_by,changed_at", "changed_at.asc,id.asc"),
    "quarantine": ("run_id,item,reasons,server_decision,server_score::text,created_at",
                   "created_at.asc,id.asc"),
    "ingestion_audit": ("run_key,outcome,detail,created_at", "id.asc"),
}


# ---------------------------------------------------------------- database -> state
LOAD_ATTEMPTS = 3


def load_state(select: Select, owner_id: str) -> dict:
    """Read every row of ``owner_id`` into the local Repository's state shape, consistently.

    The Data API reads one table per request, so an import committing in the middle could
    leave rows pointing at runs or jobs that were not read yet. Every import adds exactly one
    run row, so the run count is read before and after: if it changed, everything is read
    again."""
    own = {"owner_id": f"eq.{owner_id}"}
    for _ in range(LOAD_ATTEMPTS):
        runs_before = len(select("automation_runs", "id", own, "id.asc"))
        try:
            state = _load_state_once(select, owner_id)
        except KeyError:  # a reference to a row committed after its table was read
            continue
        if len(state["runs"]) == runs_before == len(select("automation_runs", "id", own, "id.asc")):
            return state
    raise SupabaseError("the data kept changing while it was being read (an import is running); "
                        "try again in a moment")


def _load_state_once(select: Select, owner_id: str) -> dict:
    own = {"owner_id": f"eq.{owner_id}"}
    t = {name: select(name, cols, own, order) for name, (cols, order) in _COLUMNS.items()}

    run_key = {r["id"]: r["run_key"] for r in t["automation_runs"]}
    source_by_id = {s["id"]: s for s in t["sources"]}

    persisted: dict[str, list[str]] = {}
    for e in t["evaluations"]:
        persisted.setdefault(run_key[e["run_id"]], []).append(e["job_id"])

    runs = {}
    for r in t["automation_runs"]:
        key = r["run_key"]
        runs[key] = {
            "run_id": key, "fingerprint": r["fingerprint"], "ingested_at": r["ingested_at"],
            "started_at": r["started_at"], "finished_at": r["finished_at"],
            "profile_version": r["profile_version"], "rubric_version": r["rubric_version"],
            "schema_version": r["schema_version"], "discovered_count": r["discovered_count"],
            "agent_errors": r["agent_errors"], "status": r["status"],
            "result": {"run_id": key, "status": r["status"], "accepted": r["accepted"],
                       "new_jobs": r["new_jobs"], "duplicates": r["duplicates"],
                       "rejected": r["rejected"], "quarantined": r["quarantined"],
                       "persisted_ids": persisted.get(key, []), "errors": r["item_errors"],
                       "replayed": False},
        }

    jobs = {j["id"]: dict(j) for j in t["jobs"]}

    evaluations = []
    for i, e in enumerate(t["evaluations"]):  # renumber: seq = position in ingestion order
        evaluations.append(dict(e, run_id=run_key[e["run_id"]], seq=i))

    sources = {}
    for s in t["sources"]:
        reg = {"name": s["name"], "type": s["source_type"], "checks": []}
        for k_db, k_local in (("home_url", "url"), ("last_checked_at", "last_checked_at"),
                              ("last_success_at", "last_success_at")):
            if s[k_db] is not None:
                reg[k_local] = s[k_db]
        sources[s["name"]] = reg
    for c in t["source_checks"]:
        sources[source_by_id[c["source_id"]]["name"]]["checks"].append(
            {"run_id": run_key[c["run_id"]], "status": c["status"], "note": c["note"],
             "at": c["checked_at"]})

    job_sources = [
        {"job_id": link["job_id"], "name": source_by_id[link["source_id"]]["name"],
         "type": source_by_id[link["source_id"]]["source_type"], "url": link["listing_url"],
         "run_id": run_key[link["run_id"]], "discovered_at": link["discovered_at"]}
        for link in t["job_sources"]
    ]

    applications = {}
    for a in t["applications"]:
        applications[a["job_id"]] = {
            "job_id": a["job_id"], "stage": a["stage"],
            "stage_set_manually": a["stage_set_manually"], "notes": a["notes"] or "",
            "updated_at": a["updated_at"], "applied_at": a["applied_at"], "history": []}
    for h in t["application_stage_history"]:
        if h["job_id"] in applications:
            applications[h["job_id"]]["history"].append(
                {"stage": h["stage"], "at": h["changed_at"], "by": h["changed_by"]})

    quarantine = []
    for q in t["quarantine"]:
        item = q["item"] if isinstance(q["item"], dict) else {}
        quarantine.append({
            "run_id": run_key[q["run_id"]], "at": q["created_at"], "title": item.get("title"),
            "company": item.get("company"), "original_url": item.get("original_url"),
            "reasons": q["reasons"], "server_decision": q["server_decision"],
            "server_score": q["server_score"], "item": q["item"]})

    audit = [dict(a["detail"] or {}, at=a["created_at"], run_id=a["run_key"], outcome=a["outcome"])
             for a in t["ingestion_audit"]]

    return {"store_version": 1, "runs": runs, "jobs": jobs, "evaluations": evaluations,
            "job_sources": job_sources, "sources": sources, "applications": applications,
            "quarantine": quarantine, "audit": audit}


# ---------------------------------------------------------------- state diff -> payload
_RUN_FIELDS = ("fingerprint", "schema_version", "profile_version", "rubric_version",
               "started_at", "finished_at", "status", "discovered_count", "agent_errors")
# Sent as canonical text (num_text), so both engines write the same digits to the database.
_NUMERIC_FIELDS = ("overall_score", "reported_score", "pay_monthly_usd_min", "pay_monthly_usd_max")
_EVAL_FIELDS = ("job_id", "profile_version", "rubric_version", "config_version", "overall_score",
                "reported_score", "decision", "reported_decision", "reasons", "server_overrides",
                "gates", "gate_status", "scores", "unknown_dimensions",
                "not_applicable_dimensions", "salary", "pay_status", "pay_monthly_usd_min",
                "pay_monthly_usd_max", "gaps", "rationale", "evaluated_at")


def build_payload(before: dict, after: dict) -> dict | None:
    """What one ingest_batch call added or changed, as the ingest_apply payload.

    Returns None when nothing changed (e.g. a replayed run_id)."""
    new_runs = [k for k in after["runs"] if k not in before["runs"]]
    if len(new_runs) > 1:
        raise ValueError("one payload must contain at most one run")
    run = None
    if new_runs:
        r = after["runs"][new_runs[0]]
        res = r["result"]
        run = {"run_key": r["run_id"], **{k: r[k] for k in _RUN_FIELDS},
               "discovered_count": int(r["discovered_count"]),  # JSON 5.0 is valid; SQL needs 5
               **{k: res[k] for k in ("accepted", "new_jobs", "duplicates", "rejected",
                                      "quarantined")},
               "item_errors": res["errors"]}
    key = run["run_key"] if run else None

    def tail(name: str) -> list:
        return after[name][len(before[name]):]

    evaluations = tail("evaluations")
    job_sources = tail("job_sources")
    quarantine = tail("quarantine")
    for row in (*evaluations, *job_sources, *quarantine):
        if row["run_id"] != key:
            raise ValueError("batch rows must belong to the batch's own run")

    jobs = [job for jid, job in after["jobs"].items() if before["jobs"].get(jid) != job]

    sources, checks = [], []
    for name, reg in after["sources"].items():
        old = before["sources"].get(name)
        if old == reg:
            continue
        sources.append({"name": name, "source_type": reg.get("type"), "home_url": reg.get("url"),
                        "last_checked_at": reg.get("last_checked_at"),
                        "last_success_at": reg.get("last_success_at")})
        for c in reg["checks"][len(old["checks"]) if old else 0:]:
            if c["run_id"] != key:
                raise ValueError("source checks must belong to the batch's own run")
            checks.append({"source_name": name, "status": c["status"], "note": c["note"],
                           "checked_at": c["at"]})

    applications = []
    for job_id, app in after["applications"].items():
        old = before["applications"].get(job_id)
        new_history = app["history"][len(old["history"]) if old else 0:]
        if old is not None and not new_history:
            continue
        if any(h["by"] != "system" for h in new_history):
            raise ValueError("ingestion may only record system stage changes")
        applications.append({"job_id": job_id, "stage": app["stage"], "is_new": old is None,
                             "history": [{"stage": h["stage"]} for h in new_history]})

    audit = [{"run_key": a.get("run_id") if isinstance(a.get("run_id"), str) else None,
              "outcome": a["outcome"],
              "detail": {k: v for k, v in a.items() if k not in ("at", "run_id", "outcome")}}
             for a in tail("audit")]

    payload = {
        "run": run,
        "sources": sources,
        "jobs": jobs,
        "evaluations": [{k: num_text(e[k]) if k in _NUMERIC_FIELDS else e[k] for k in _EVAL_FIELDS}
                        for e in evaluations],
        "job_sources": [{"job_id": s["job_id"], "source_name": s["name"], "listing_url": s["url"],
                         "discovered_at": s["discovered_at"]} for s in job_sources],
        "source_checks": checks,
        "applications": applications,
        "quarantine": [{"item": q["item"], "reasons": q["reasons"],
                        "server_decision": q["server_decision"],
                        "server_score": num_text(q["server_score"])} for q in quarantine],
        "audit": audit,
    }
    if run is None and not any(v for k, v in payload.items() if k != "run"):
        return None
    return payload


STALE_STATE = "40001"  # ingest_apply: another import committed after this one read the data
INGEST_ATTEMPTS = 3


def ingest_to_supabase(raw, client, owner_id: str, config: Config, *,
                       save: bool = True) -> tuple[IngestResult, dict | None]:
    """Run the normal engine against the owner's data, then save the result atomically.

    ``client`` needs ``select`` and ``rpc`` (the secret-key RestClient, or a test fake).
    With ``save=False`` nothing is written (dry run); the payload is returned instead.
    The payload says which state it was computed from (``base_runs``). With migration
    20261211090000 the database refuses it if another import committed in between, and the
    batch is simply recomputed from fresh data (up to INGEST_ATTEMPTS times).
    Raises SupabaseError if saving fails; in that case nothing from the batch was saved."""
    for attempt in range(1, INGEST_ATTEMPTS + 1):
        repo = Repository(None)
        repo.state = load_state(client.select, owner_id)
        before = copy.deepcopy(repo.state)
        result = ingest_batch(raw, repo, config)
        payload = build_payload(before, repo.state)
        if payload is None:
            return result, None
        payload["base_runs"] = len(before["runs"])
        if not save:
            return result, payload
        try:
            return result, client.rpc("ingest_apply", {"p_owner": owner_id, "p_payload": payload})
        except SupabaseError as exc:
            if STALE_STATE not in str(exc) or attempt == INGEST_ATTEMPTS:
                raise
    raise AssertionError("unreachable")  # pragma: no cover


# ---------------------------------------------------------------- dashboard repository
class SupabaseRepository(Repository):
    """Read-mostly repository for the signed-in user (publishable key + user session)."""

    def __init__(self, client, owner_id: str):
        super().__init__(None)
        self.client = client
        self.owner_id = owner_id
        self.state = load_state(client.select, owner_id)

    def commit(self) -> None:  # every write below is already saved in the database
        return None

    def set_favorite(self, job_id: str, value: bool) -> None:
        if job_id not in self.state["jobs"]:
            raise KeyError(job_id)
        n = self.client.update("jobs", {"favorite": bool(value)},
                               {"id": f"eq.{job_id}", "owner_id": f"eq.{self.owner_id}"})
        if n != 1:
            raise KeyError(job_id)
        super().set_favorite(job_id, value)

    def user_set_stage(self, job_id: str, stage: str, notes: str | None = None) -> None:
        if stage not in STAGES:
            raise ValueError(f"unknown stage {stage!r}")
        if job_id not in self.state["jobs"]:
            raise KeyError(job_id)
        self.client.rpc("set_application_stage",
                        {"p_job_id": job_id, "p_stage": stage, "p_notes": notes})
        super().user_set_stage(job_id, stage, notes)
