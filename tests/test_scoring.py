from decimal import Decimal

import pytest

from career_intel.mock import scores
from career_intel.scoring import (
    compute_score,
    format_score,
    passes_threshold,
    scores_conflict,
)

ALL = ("experience", "hard_skills", "responsibilities", "seniority", "tools", "education")


def test_exactly_90_fails(cfg):
    r = compute_score(scores(**{d: 90 for d in ALL}), cfg)
    assert r.total == Decimal(90)
    assert not passes_threshold(r.total, cfg)


def test_90_01_passes(cfg):
    s = scores(experience=90.04, **{d: 90 for d in ALL if d != "experience"})
    r = compute_score(s, cfg)
    assert r.total == Decimal("90.01")
    assert passes_threshold(r.total, cfg)


def test_tiny_margin_above_90_passes_and_is_not_rounded(cfg):
    s = scores(education=90.01, **{d: 90 for d in ALL if d != "education"})
    r = compute_score(s, cfg)
    assert r.total == Decimal("90.0005")
    assert passes_threshold(r.total, cfg)
    assert format_score(r.total) == "90.0005"  # never shown as "90.00" when it qualifies


def test_display_truncates_never_rounds_up():
    assert format_score(Decimal("89.999")) == "89.99"
    assert format_score(Decimal("90")) == "90.00"          # fails: shown as 90.00
    assert format_score(Decimal("90.009")) == "90.009"     # passes: extra decimals shown
    assert format_score(Decimal("90.0000001")) == "> 90"
    assert format_score(Decimal("91.239")) == "91.23"
    assert format_score(None) == "—"


def test_weighted_mean(cfg):
    s = scores(experience=100, hard_skills=80, responsibilities=60, seniority=40, tools=20,
               education=0)
    # (100*25 + 80*25 + 60*20 + 40*15 + 20*10 + 0*5) / 100
    assert compute_score(s, cfg).total == Decimal("65")


def test_not_applicable_renormalises(cfg):
    s = scores(education="na", **{d: 95 for d in ALL if d != "education"})
    r = compute_score(s, cfg)
    assert r.total == Decimal(95)
    assert r.not_applicable == ("education",)


def test_null_without_flag_counts_as_zero(cfg):
    s = scores(**{d: 100 for d in ALL})
    s["tools"]["score"] = None
    r = compute_score(s, cfg)
    assert r.total == Decimal(90)
    assert r.unknown == ("tools",)
    assert not passes_threshold(r.total, cfg)


def test_not_applicable_on_core_dimensions_is_ignored(cfg):
    # Only tools/education may be N/A; the flag elsewhere counts as unknown (0).
    r = compute_score(scores(**{d: "na" for d in ALL}), cfg)
    assert r.not_applicable == ("tools", "education")
    assert r.total == 0
    assert not passes_threshold(r.total, cfg)


def test_out_of_range_rejected(cfg):
    s = scores()
    s["tools"]["score"] = 101
    with pytest.raises(ValueError):
        compute_score(s, cfg)


def test_conflict_tolerance():
    assert not scores_conflict(90.005, Decimal("90.01"))
    assert scores_conflict(94, Decimal("80"))
    assert not scores_conflict(None, Decimal("80"))
    assert scores_conflict(80, None)
