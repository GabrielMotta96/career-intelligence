"""Batch validation: JSON parsing, JSON Schema (v1.0 and v1.1) and cross-field checks.

Errors located under jobs[i] are per-item (that job is rejected, others continue).
Any other error rejects the whole batch.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache

from jsonschema import Draft202012Validator

from .config import SCHEMA_PATH, Config
from .sanitize import safe_url
from .scoring import NA_ALLOWED

MAX_BATCH_BYTES = 2_000_000


class BatchRejected(ValueError):
    """The whole batch is unusable."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class ValidationReport:
    batch: dict
    item_errors: dict[int, list[str]] = field(default_factory=dict)

    def valid_indexes(self) -> list[int]:
        return [i for i in range(len(self.batch["jobs"])) if i not in self.item_errors]


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    with SCHEMA_PATH.open(encoding="utf-8") as fh:
        schema = json.load(fh)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def _reject_constant(name: str):
    raise ValueError(f"non-finite number {name} is not allowed")


def parse_batch(raw: str | bytes | dict) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if len(raw) > MAX_BATCH_BYTES:
        raise BatchRejected([f"batch exceeds {MAX_BATCH_BYTES} bytes"])
    try:
        data = json.loads(raw.decode("utf-8-sig"), parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError) as exc:
        raise BatchRejected([f"invalid JSON: {exc}"]) from None
    if not isinstance(data, dict):
        raise BatchRejected(["batch must be a JSON object"])
    return data


def _path(err) -> str:
    return "/".join(str(p) for p in err.absolute_path) or "(root)"


def _has_non_finite(value) -> bool:
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(_has_non_finite(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_non_finite(v) for v in value)
    return False


def _parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _filled(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _job_cross_checks(job: dict) -> list[str]:
    errors: list[str] = []
    if _has_non_finite(job):
        errors.append("non-finite number present")
    urls = [job["original_url"]] + [s["url"] for s in job["sources"]]
    urls += [g.get("source_url") for g in job["gates"].values() if g.get("source_url")]
    if job["salary"].get("source_url"):
        urls.append(job["salary"]["source_url"])
    for url in urls:
        if safe_url(url) is None:
            errors.append(f"unsafe or malformed URL: {url[:200]!r}")
    sal = job["salary"]
    if sal["minimum"] is not None and sal["maximum"] is not None and sal["minimum"] > sal["maximum"]:
        errors.append("salary minimum greater than maximum")
    if (
        sal["monthly_usd_min"] is not None
        and sal["monthly_usd_max"] is not None
        and sal["monthly_usd_min"] > sal["monthly_usd_max"]
    ):
        errors.append("salary monthly_usd_min greater than monthly_usd_max")
    if sal["kind"] != "unknown" and sal["minimum"] is None and sal["maximum"] is None:
        errors.append(f"salary kind '{sal['kind']}' requires minimum or maximum")
    if sal["kind"] == "unknown" and (sal["minimum"] is not None or sal["maximum"] is not None):
        errors.append("salary kind 'unknown' must not carry amounts")
    if job["decision"] == "qualified" and job["overall_score"] is None:
        errors.append("qualified decision requires overall_score")
    for name, gate in job["gates"].items():
        if gate["status"] in ("pass", "fail") and not (_filled(gate["evidence"]) or gate["source_url"]):
            errors.append(f"gate '{name}' status '{gate['status']}' requires evidence or source_url")
    for dim, item in job["scores"].items():
        if item.get("not_applicable"):
            if dim not in NA_ALLOWED:
                errors.append(f"score '{dim}' cannot be not_applicable (only {sorted(NA_ALLOWED)})")
            if item["score"] is not None:
                errors.append(f"score '{dim}' marked not_applicable must have null score")
            if not _filled(item["explanation"]):
                errors.append(f"score '{dim}' not_applicable requires an explanation")
    return errors


def validate_batch(raw: str | bytes | dict, config: Config) -> ValidationReport:
    batch = parse_batch(raw)
    batch_errors: list[str] = []
    item_errors: dict[int, list[str]] = {}

    for err in _validator().iter_errors(batch):
        path = list(err.absolute_path)
        if len(path) >= 2 and path[0] == "jobs" and isinstance(path[1], int):
            item_errors.setdefault(path[1], []).append(f"{_path(err)}: {err.message}")
        else:
            batch_errors.append(f"{_path(err)}: {err.message}")

    if batch_errors:
        raise BatchRejected(batch_errors)

    jobs = batch["jobs"]
    if len(jobs) > config.max_jobs_per_run:
        raise BatchRejected([f"batch has {len(jobs)} jobs; limit is {config.max_jobs_per_run}"])
    if batch["discovered_count"] < len(jobs):
        raise BatchRejected(["discovered_count is smaller than the number of jobs"])
    if _parse_dt(batch["finished_at"]) < _parse_dt(batch["started_at"]):
        raise BatchRejected(["finished_at is before started_at"])
    for check in batch["source_checks"]:
        if safe_url(check["url"]) is None:
            raise BatchRejected([f"unsafe source_check URL: {check['url'][:200]!r}"])

    for i, job in enumerate(jobs):
        if i in item_errors:
            continue
        problems = _job_cross_checks(job)
        if problems:
            item_errors[i] = problems
    return ValidationReport(batch, item_errors)
