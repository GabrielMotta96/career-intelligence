from career_intel.decision import evaluate
from career_intel.mock import gate, job, salary, scores

ALL = ("experience", "hard_skills", "responsibilities", "seniority", "tools", "education")


def with_gate(name, status, evidence="Evidence."):
    j = job()
    j["gates"][name] = gate(status, evidence)
    return j


def test_qualified_happy_path(cfg):
    ev = evaluate(job(), cfg)
    assert ev.decision == "qualified"
    assert ev.reasons


def test_expired_is_archived_even_if_perfect(cfg):
    assert evaluate(job(availability="expired"), cfg).decision == "archived"


def test_failed_gate_rejects_regardless_of_score(cfg):
    for g in ("geography", "language", "authorization", "attendance", "mandatory_qualifications"):
        assert evaluate(with_gate(g, "fail"), cfg).decision == "rejected", g


def test_unknown_gate_goes_to_review(cfg):
    ev = evaluate(with_gate("authorization", "unknown", None), cfg)
    assert ev.decision == "review"
    assert any("authorization" in r for r in ev.reasons)


def test_score_90_rejected_9001_qualified(cfg):
    at_90 = job(scores=scores(**{d: 90 for d in ALL}))
    above = job(scores=scores(experience=90.04, **{d: 90 for d in ALL if d != "experience"}))
    assert evaluate(at_90, cfg).decision == "rejected"
    assert evaluate(above, cfg).decision == "qualified"


def test_9001_without_pay_is_review_not_qualified(cfg):
    above = job(scores=scores(experience=90.04, **{d: 90 for d in ALL if d != "experience"}),
                salary=salary(kind="unknown"))
    assert evaluate(above, cfg).decision == "review"


def test_9001_with_unknown_gate_is_review(cfg):
    j = with_gate("geography", "unknown", None)
    j["scores"] = scores(experience=90.04, **{d: 90 for d in ALL if d != "experience"})
    assert evaluate(j, cfg).decision == "review"


def test_unknown_salary_goes_to_review(cfg):
    assert evaluate(job(salary=salary(kind="unknown")), cfg).decision == "review"


def test_below_target_rejected_and_negotiable_reviewed(cfg):
    assert evaluate(job(salary=salary(minimum=1500, maximum=2000)), cfg).decision == "rejected"
    neg = salary(minimum=1500, maximum=2000, negotiable_evidence="Open to negotiation.")
    assert evaluate(job(salary=neg), cfg).decision == "review"


def test_low_confidence_estimate_review_medium_qualifies(cfg):
    low = salary(kind="estimated", confidence="low")
    med = salary(kind="estimated", confidence="medium")
    assert evaluate(job(salary=low), cfg).decision == "review"
    assert evaluate(job(salary=med), cfg).decision == "qualified"


def test_availability_unknown_is_review(cfg):
    assert evaluate(job(availability="unknown"), cfg).decision == "review"


def test_server_language_check_overrides_agent_pass(cfg):
    ev = evaluate(job(required_languages=["en", "German"]), cfg)
    assert ev.decision == "rejected"
    assert ev.gates["language"] == "fail"
    assert ev.server_overrides


def test_language_aliases_accepted(cfg):
    assert evaluate(job(required_languages=["English", "pt-BR", "Español"]), cfg).decision == \
        "qualified"


def test_country_list_without_brazil_fails_geography(cfg):
    j = job(remote_scope={"type": "countries", "countries": ["US", "CA"]})
    assert evaluate(j, cfg).decision == "rejected"
    j2 = job(remote_scope={"type": "countries", "countries": ["BR"]})
    assert evaluate(j2, cfg).decision == "qualified"


def test_brazil_domestic_employer_can_qualify(cfg):
    j = job(employer_region="brazil", domestic_only=True,
            remote_scope={"type": "countries", "countries": ["BR"]})
    assert evaluate(j, cfg).decision == "qualified"


def test_missing_dimension_evidence_goes_to_review_even_above_90(cfg):
    s = scores(**{d: 100 for d in ALL})
    s["education"]["score"] = None  # 95 total, but evidence missing
    assert evaluate(job(scores=s), cfg).decision == "review"
