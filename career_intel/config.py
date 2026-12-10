"""Load evaluation configuration (weights, threshold, salary target, languages).

The default is the non-private example in config/. A private file such as
profile/search_preferences.json is only used when CI_PREFERENCES_PATH points to it.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PREFERENCES = PROJECT_ROOT / "config" / "preferences.example.json"
SCHEMA_PATH = PROJECT_ROOT / "automations" / "job_batch.schema.v1_1.json"

DIMENSIONS = ("experience", "hard_skills", "responsibilities", "seniority", "tools", "education")


@dataclass(frozen=True)
class Config:
    version: str
    weights: dict[str, Decimal]
    threshold: Decimal
    target_monthly_usd: Decimal
    allowed_languages: frozenset[str]
    max_jobs_per_run: int = 50
    seniority_priority: tuple[str, ...] = field(default_factory=tuple)


def from_dict(data: dict) -> Config:
    weights = data["weights"]
    missing = [d for d in DIMENSIONS if d not in weights]
    if missing:
        raise ValueError(f"weights missing dimensions: {missing}")
    if any(Decimal(str(w)) < 0 for w in weights.values()):
        raise ValueError("weights must be non-negative")
    if str(data["salary"].get("currency", "USD")).upper() != "USD":
        raise ValueError("salary.target_monthly must be in USD (the engine compares monthly USD)")
    if Decimal(str(data.get("minimum_match_exclusive", 90))) < 90:
        raise ValueError("minimum_match_exclusive below 90 is not allowed: the database refuses "
                         "'qualified' at or below 90 (evaluations check constraint)")
    return Config(
        version=str(data.get("version", "unknown")),
        weights={d: Decimal(str(weights[d])) for d in DIMENSIONS},
        threshold=Decimal(str(data.get("minimum_match_exclusive", 90))),
        target_monthly_usd=Decimal(str(data["salary"]["target_monthly"])),
        allowed_languages=frozenset(x.lower() for x in data.get("allowed_required_languages", [])),
        max_jobs_per_run=int(data.get("automation", {}).get("max_jobs_per_run", 50)),
        seniority_priority=tuple(data.get("seniority_priority", [])),
    )


def load_config(path: str | Path | None = None) -> Config:
    path = Path(path or os.environ.get("CI_PREFERENCES_PATH") or DEFAULT_PREFERENCES)
    if not path.is_absolute():  # relative paths (e.g. from .env) are relative to the project
        path = PROJECT_ROOT / path
    with path.open(encoding="utf-8") as fh:
        return from_dict(json.load(fh))
