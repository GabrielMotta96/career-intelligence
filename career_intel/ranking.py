"""Ranking of qualified roles. Ranking never changes the fit score.

Sort order: seniority tier, employer region tier (US/EU/UK first, Brazil-domestic last),
fit score, pay confidence, recency.
"""

from __future__ import annotations

import re
from decimal import Decimal

SENIORITY_TIERS = {
    "executive": 0, "vp": 1, "director": 2, "head": 3, "senior_manager": 4, "manager": 5,
    "lead": 6, "senior_ic": 7, "mid": 8, "junior": 9, "unknown": 10,
}
_SENIORITY_PATTERNS = [
    ("executive", r"\b(chief \w+ officer|cmo|c-level)\b"),  # not "CRO": usually conversion rate optimisation
    ("vp", r"\b(vp|svp|evp|vice president)\b"),
    ("director", r"\bdirector\b"),
    ("head", r"\bhead of\b|\bhead\b"),
    ("senior_manager", r"\bsenior manager\b|\bsr\.? manager\b"),
    ("manager", r"\bmanager\b"),
    ("lead", r"\blead\b"),
    ("senior_ic", r"\b(senior|sr\.?)\b"),
    ("junior", r"\b(junior|jr\.?|intern|trainee)\b"),
]
REGION_TIERS = {"us": 0, "eu": 0, "uk": 0, "latam": 1, "other": 1, "unknown": 2, "brazil": 3}
PAY_CONFIDENCE = {"high": 0, "medium": 1, "low": 2, "unknown": 3}


def seniority_level(job: dict) -> str:
    level = job.get("seniority_level")
    if level:
        return level
    text = f"{job.get('seniority') or ''} {job.get('title') or ''}".lower()
    for name, pattern in _SENIORITY_PATTERNS:
        if re.search(pattern, text):
            return name
    return "unknown"


def region_tier(job: dict) -> int:
    if job.get("domestic_only") and job.get("employer_region") in (None, "brazil", "unknown"):
        return REGION_TIERS["brazil"]
    return REGION_TIERS.get(job.get("employer_region") or "unknown", 2)


def rank_key(row: dict) -> tuple:
    score = Decimal(row["score"]) if row.get("score") is not None else Decimal(-1)
    return (
        SENIORITY_TIERS.get(row.get("seniority_level") or "unknown", SENIORITY_TIERS["unknown"]),
        region_tier(row),
        -score,
        PAY_CONFIDENCE.get(row.get("pay_confidence") or "unknown", 3),
        _neg_date(row.get("published_date") or row.get("first_seen_at") or ""),
    )


def _neg_date(value: str) -> tuple:
    # Newer first: invert each character's ordinal so a plain ascending sort works.
    # Undated jobs sort after all dated ones.
    if not value:
        return (1,)
    return (0, *(-ord(c) for c in value[:10]))


def rank(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=rank_key)
