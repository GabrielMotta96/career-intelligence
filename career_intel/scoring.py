"""Weighted fit score, recomputed server-side from per-dimension scores.

Rules (profile/evaluation_rules.md):
- total = sum(score * weight) / sum(applicable weights), exact Decimal arithmetic.
- Only ``tools`` and ``education`` (15% of weight) may be flagged ``not_applicable`` and
  renormalised. The flag on any other dimension is ignored and treated as unknown (0).
- A positive score with no evidence reference is "unsupported" and sends the job to review.
- A null score WITHOUT that flag is unknown evidence and counts as 0 (never free points).
- Qualification threshold is strictly greater than 90; display truncates, never rounds up.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Context, Decimal

from .config import DIMENSIONS, Config

SCORE_TOLERANCE = Decimal("0.01")
NA_ALLOWED = frozenset({"tools", "education"})
DEFAULT_THRESHOLD = Decimal(90)


@dataclass(frozen=True)
class ScoreResult:
    total: Decimal | None
    applicable: tuple[str, ...]
    not_applicable: tuple[str, ...]
    unknown: tuple[str, ...]
    unsupported: tuple[str, ...] = ()


def to_decimal(value) -> Decimal:
    if isinstance(value, bool):
        raise TypeError("boolean is not a score")
    return Decimal(str(value))


def num_text(value) -> str | None:
    """Canonical text of a number for storage and messages: plain notation, no exponent, no
    trailing zeros ("95", "93.5", "0.0000001"). Both engines produce exactly this text, so the
    database receives the same digits whichever engine computed them."""
    if value is None:
        return None
    d = value if isinstance(value, Decimal) else to_decimal(value)
    if d.is_zero():
        return "0"
    return format(d.normalize(Context(prec=100)), "f")


def compute_score(scores: dict, config: Config) -> ScoreResult:
    applicable, na, unknown, unsupported = [], [], [], []
    weighted = Decimal(0)
    weight_sum = Decimal(0)
    for dim in DIMENSIONS:
        item = scores.get(dim) or {}
        weight = config.weights[dim]
        if item.get("not_applicable") is True and dim in NA_ALLOWED:
            na.append(dim)
            continue
        raw = item.get("score")
        if raw is None:
            unknown.append(dim)
            value = Decimal(0)
        else:
            value = to_decimal(raw)
            if not value.is_finite() or value < 0 or value > 100:
                raise ValueError(f"score for {dim} out of range: {raw}")
            evidence = [e for e in item.get("evidence") or [] if isinstance(e, str) and e.strip()]
            if value > 0 and not evidence:
                unsupported.append(dim)
        applicable.append(dim)
        weighted += value * weight
        weight_sum += weight
    total = (weighted / weight_sum) if weight_sum > 0 else None
    return ScoreResult(total, tuple(applicable), tuple(na), tuple(unknown), tuple(unsupported))


def passes_threshold(total: Decimal | None, config: Config) -> bool:
    return total is not None and total > config.threshold


def truncate(total: Decimal | None, places: int = 2) -> Decimal | None:
    if total is None:
        return None
    return total.quantize(Decimal(1).scaleb(-places), rounding=ROUND_DOWN)


def format_score(total: Decimal | float | str | None, threshold: Decimal = DEFAULT_THRESHOLD) -> str:
    """Two decimals, truncated (never rounded up). Just above the threshold, more decimals are
    shown so a qualifying 90.0005 never reads as "90.00" (which would look like a fail)."""
    if total is None:
        return "—"
    value = to_decimal(total)
    shown = truncate(value)
    if value > threshold and shown <= threshold:
        fine = truncate(value, 6)
        return f"{fine.normalize():f}" if fine > threshold else f"> {threshold.normalize():f}"
    return f"{shown}"


def scores_conflict(reported, computed: Decimal | None) -> bool:
    """True when the agent-reported total disagrees with the server total."""
    if reported is None:
        return False
    if computed is None:
        return True
    return abs(to_decimal(reported) - computed) > SCORE_TOLERANCE
