from decimal import Decimal

from career_intel import compensation as comp
from career_intel.mock import salary


def test_annual_and_hourly_normalisation():
    assert comp.to_monthly(48000, "year") == Decimal(4000)
    assert comp.to_monthly(30, "hour", 40) == Decimal(30 * 40 * 52) / 12
    assert comp.to_monthly(30, "hour", None) is None  # hours unknown -> no assumption
    assert comp.to_monthly(500, "day") is None
    assert comp.to_monthly(None, "month") is None


def test_unknown_is_none_not_zero(cfg):
    p = comp.assess_pay(salary(kind="unknown"), cfg)
    assert p.status == comp.UNKNOWN
    assert p.monthly_usd_min is None and p.monthly_usd_max is None


def test_meets_and_range_reaching_target(cfg):
    assert comp.assess_pay(salary(minimum=4000, maximum=5000), cfg).status == comp.MEETS
    assert comp.assess_pay(salary(minimum=2500, maximum=3500), cfg).status == comp.CREDIBLE


def test_below_target_and_negotiable(cfg):
    assert comp.assess_pay(salary(minimum=2000, maximum=2900), cfg).status == comp.BELOW
    neg = salary(minimum=2000, maximum=2900, negotiable_evidence="Flexible for seniors.")
    assert comp.assess_pay(neg, cfg).status == comp.BELOW_NEGOTIABLE


def test_estimate_confidence_rules(cfg):
    low = salary(kind="estimated", minimum=4000, maximum=5000, confidence="low")
    med = salary(kind="estimated", minimum=4000, maximum=5000, confidence="medium")
    no_ev = salary(kind="estimated", minimum=4000, maximum=5000, confidence="high", evidence=None)
    assert comp.assess_pay(low, cfg).status == comp.LOW_CONFIDENCE
    assert comp.assess_pay(med, cfg).status == comp.MEETS
    assert comp.assess_pay(no_ev, cfg).status == comp.UNSUPPORTED


def test_foreign_currency_requires_rate(cfg):
    no_rate = salary(currency="EUR", minimum=50000, maximum=60000, period="year")
    assert comp.assess_pay(no_rate, cfg).status == comp.UNKNOWN
    rate_only = dict(no_rate, fx_rate=1.1)  # rate without source/date is not enough
    assert comp.assess_pay(rate_only, cfg).status == comp.UNKNOWN
    with_rate = dict(no_rate, fx_rate=1.1, fx_rate_source="ECB reference rate",
                     fx_rate_date="2026-12-09")
    p = comp.assess_pay(with_rate, cfg)
    assert p.status == comp.MEETS
    assert p.monthly_usd_min == Decimal(50000) / 12 * Decimal("1.1")


def test_hourly_part_time_uses_stated_hours(cfg):
    part = salary(minimum=40, maximum=40, period="hour", weekly_hours=15)
    p = comp.assess_pay(part, cfg)
    assert p.monthly_usd_min == Decimal(40 * 15 * 52) / 12  # 2600
    assert p.status == comp.BELOW
