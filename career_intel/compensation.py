"""Compensation normalisation and target assessment (server-side recomputation).

- Unknown pay is None, never 0.
- annual / 12; weekly * 52 / 12; hourly * weekly_hours * 52 / 12 only when hours are known.
- Daily rates are not normalised (days per week unknown).
- Non-USD amounts are converted only with a positive fx_rate (USD per unit) AND a recorded
  fx_rate_source AND fx_rate_date. The agent's monthly_usd_* values are never trusted.
- Pay counts toward qualification only with evidence: disclosed pay needs a quote or a
  source URL; estimates need a quote, a source URL and medium/high confidence.
- Variable pay is kept separate and not added to base.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .config import Config

# Pay statuses used by the decision engine.
MEETS = "meets"
CREDIBLE = "credible_potential"
BELOW = "below"
BELOW_NEGOTIABLE = "below_negotiable"
LOW_CONFIDENCE = "low_confidence_estimate"
UNSUPPORTED = "unsupported"
ESTIMATE_BELOW = "estimate_below_target"
UNKNOWN = "unknown"

PAY_OK = {MEETS, CREDIBLE}
PAY_REVIEW = {UNKNOWN, LOW_CONFIDENCE, BELOW_NEGOTIABLE, UNSUPPORTED, ESTIMATE_BELOW}

_TWELVE = Decimal(12)
_WEEKS = Decimal(52)


@dataclass(frozen=True)
class PayAssessment:
    status: str
    monthly_usd_min: Decimal | None
    monthly_usd_max: Decimal | None
    reason: str


def _d(value) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def to_monthly(amount, period: str | None, weekly_hours=None) -> Decimal | None:
    amount = _d(amount)
    if amount is None or period is None:
        return None
    if period == "month":
        return amount
    if period == "year":
        return amount / _TWELVE
    if period == "week":
        return amount * _WEEKS / _TWELVE
    if period == "hour":
        hours = _d(weekly_hours)
        if hours is None or hours <= 0:
            return None
        return amount * hours * _WEEKS / _TWELVE
    return None  # "day" and anything else: not normalisable without more data


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def monthly_usd_range(salary: dict) -> tuple[Decimal | None, Decimal | None]:
    currency = _text(salary.get("currency")).upper()
    if not currency:
        return None, None
    period, hours = salary.get("period"), salary.get("weekly_hours")
    lo = to_monthly(salary.get("minimum"), period, hours)
    hi = to_monthly(salary.get("maximum"), period, hours)
    if currency == "USD":
        return lo, hi
    fx = _d(salary.get("fx_rate"))
    if fx is None or fx <= 0 or not _text(salary.get("fx_rate_source")) or not salary.get("fx_rate_date"):
        return None, None
    return (lo * fx if lo is not None else None, hi * fx if hi is not None else None)


def assess_pay(salary: dict, config: Config) -> PayAssessment:
    kind = salary.get("kind", "unknown")
    if kind == "unknown":
        return PayAssessment(UNKNOWN, None, None, "Compensation not disclosed")
    lo, hi = monthly_usd_range(salary)
    if lo is None and hi is None:
        return PayAssessment(UNKNOWN, None, None, "Compensation could not be normalised to monthly USD")
    has_evidence = bool(_text(salary.get("evidence")))
    has_source = bool(_text(salary.get("source_url")))
    if kind == "estimated":
        if salary.get("confidence") not in ("medium", "high"):
            return PayAssessment(LOW_CONFIDENCE, lo, hi, "Estimate has low/unknown confidence")
        if not (has_evidence and has_source):
            return PayAssessment(UNSUPPORTED, lo, hi, "Estimate lacks evidence quote and source URL")
    elif not (has_evidence or has_source):
        return PayAssessment(UNSUPPORTED, lo, hi, "Disclosed pay lacks evidence quote or source URL")
    target = config.target_monthly_usd
    floor = lo if lo is not None else hi
    ceiling = hi if hi is not None else lo
    label = "Estimated" if kind == "estimated" else "Disclosed"
    if lo is not None and floor >= target:
        return PayAssessment(MEETS, lo, hi, f"{label} pay meets target")
    if ceiling >= target:
        return PayAssessment(CREDIBLE, lo, hi, f"{label} range reaches target")
    if kind == "estimated":  # an estimate is not a confirmed below-target salary
        return PayAssessment(ESTIMATE_BELOW, lo, hi, "Estimated pay below target (not confirmed)")
    if _text(salary.get("negotiable_evidence")):
        return PayAssessment(
            BELOW_NEGOTIABLE, lo, hi, f"{label} pay below target; negotiability documented"
        )
    return PayAssessment(BELOW, lo, hi, f"{label} pay below target")
