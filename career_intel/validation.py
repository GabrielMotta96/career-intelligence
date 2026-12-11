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
MAX_SAFE_INT = 2**53 - 1  # larger integers are not exact in JavaScript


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
    except RecursionError:
        raise BatchRejected([TOO_DEEP]) from None
    except (ValueError, UnicodeDecodeError) as exc:
        raise BatchRejected([f"invalid JSON: {exc}"]) from None
    if not isinstance(data, dict):
        raise BatchRejected(["batch must be a JSON object"])
    if _too_deep(data):
        raise BatchRejected([TOO_DEEP])
    if _has_unsafe_int(data):
        raise BatchRejected([f"integer outside +/-{MAX_SAFE_INT} (not exact in every engine)"])
    bad = _bad_text(data)
    if bad:
        raise BatchRejected([bad])
    return data


MAX_DEPTH = 512
TOO_DEEP = f"invalid JSON: nested deeper than {MAX_DEPTH} levels"


def _too_deep(value) -> bool:
    """A value nested deeper than MAX_DEPTH levels (the top object is level 0)."""
    stack = [(value, 0)]
    while stack:
        v, depth = stack.pop()
        if depth > MAX_DEPTH:
            return True
        if isinstance(v, dict):
            stack.extend((x, depth + 1) for x in v.values())
        elif isinstance(v, list):
            stack.extend((x, depth + 1) for x in v)
    return False


def _bad_text(value) -> str | None:
    """Text the database cannot store: NUL characters and unpaired UTF-16 surrogates
    (both are possible through JSON escapes such as \\u0000 or \\ud800)."""
    stack = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            stack.extend(v.keys())
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
        elif isinstance(v, str):
            if "\x00" in v:
                return "text contains a NUL character (\\u0000), which cannot be stored"
            if any("\ud800" <= c <= "\udfff" for c in v):
                return "text contains an unpaired UTF-16 surrogate (invalid Unicode)"
    return None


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


def _has_unsafe_int(value) -> bool:
    stack = [value]  # iterative: deeply nested input must not exhaust Python's recursion limit
    while stack:
        v = stack.pop()
        if isinstance(v, bool):
            continue
        if isinstance(v, int):
            if abs(v) > MAX_SAFE_INT:
                return True
        elif isinstance(v, dict):
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
    return False


def _parse_dt(value: str) -> datetime:
    # RFC 3339 allows lower-case "t" and "z" (the schema accepts them); fromisoformat does not.
    return datetime.fromisoformat(value.upper().replace("Z", "+00:00"))


def _filled(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _job_cross_checks(job: dict) -> list[str]:
    errors: list[str] = []
    for name in ("discovered_at", "evaluated_at"):
        if job[name].endswith("\n"):
            errors.append(f"{name}: not a valid RFC 3339 date-time")
    if _has_non_finite(job):
        errors.append("non-finite number present")
    urls = [job["original_url"]] + [s["url"] for s in job["sources"]]
    urls += [g.get("source_url") for g in job["gates"].values() if g.get("source_url")]
    if job["salary"].get("source_url"):
        urls.append(job["salary"]["source_url"])
    for url in urls:
        if safe_url(url) is None:
            errors.append("unsafe or malformed URL (only public http/https addresses are accepted)")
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
                errors.append(f"score '{dim}' cannot be not_applicable")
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

    # The schema's date-time check (like any Python "$" regex) lets one trailing newline
    # through; such a value cannot be parsed or compared, so it is refused here.
    for name in ("started_at", "finished_at"):
        if batch[name].endswith("\n"):
            raise BatchRejected([f"{name}: not a valid RFC 3339 date-time"])
    jobs = batch["jobs"]
    if len(jobs) > config.max_jobs_per_run:
        raise BatchRejected([f"batch has {len(jobs)} jobs; limit is {config.max_jobs_per_run}"])
    if batch["discovered_count"] < len(jobs):
        raise BatchRejected(["discovered_count is smaller than the number of jobs"])
    if _parse_dt(batch["finished_at"]) < _parse_dt(batch["started_at"]):
        raise BatchRejected(["finished_at is before started_at"])
    for check in batch["source_checks"]:
        if safe_url(check["url"]) is None:
            raise BatchRejected(["unsafe source_check URL"])

    for i, job in enumerate(jobs):
        if i in item_errors:
            continue
        problems = _job_cross_checks(job)
        if problems:
            item_errors[i] = problems
    return ValidationReport(batch, item_errors)
