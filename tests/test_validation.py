import json

import pytest

from career_intel.mock import batch, consistent, job, salary
from career_intel.validation import BatchRejected, validate_batch


def good(cfg, n=1):
    return batch([consistent(job(i), cfg) for i in range(1, n + 1)])


def test_valid_batch_v11(cfg):
    assert validate_batch(good(cfg, 3), cfg).item_errors == {}


def test_v10_batch_still_accepted(cfg):
    b = good(cfg)
    b["schema_version"] = "1.0"
    for j in b["jobs"]:
        for key in ("employer_region",):
            j.pop(key, None)
    assert validate_batch(b, cfg).item_errors == {}


@pytest.mark.parametrize("raw", [b"not json", b"[]", b'{"a": NaN}', "\u0000"])
def test_malformed_json_rejected(cfg, raw):
    with pytest.raises(BatchRejected):
        validate_batch(raw, cfg)


def test_missing_required_envelope_field(cfg):
    b = good(cfg)
    del b["run_id"]
    with pytest.raises(BatchRejected):
        validate_batch(b, cfg)


def test_unknown_schema_version(cfg):
    b = good(cfg)
    b["schema_version"] = "9.9"
    with pytest.raises(BatchRejected):
        validate_batch(b, cfg)


def test_too_many_jobs(cfg):
    with pytest.raises(BatchRejected):
        validate_batch(good(cfg, 51), cfg)


def test_oversize_payload(cfg):
    with pytest.raises(BatchRejected):
        validate_batch(b"{" + b" " * 2_000_001 + b"}", cfg)


def test_discovered_count_and_time_order(cfg):
    b = good(cfg, 2)
    b["discovered_count"] = 1
    with pytest.raises(BatchRejected):
        validate_batch(b, cfg)
    b = good(cfg)
    b["finished_at"] = "2026-12-09T10:00:00Z"
    with pytest.raises(BatchRejected):
        validate_batch(b, cfg)


def test_bad_item_is_isolated(cfg):
    b = good(cfg, 3)
    b["jobs"][1]["original_url"] = "javascript:alert(1)"
    report = validate_batch(b, cfg)
    assert list(report.item_errors) == [1]
    assert report.valid_indexes() == [0, 2]


def test_item_type_errors(cfg):
    b = good(cfg, 4)
    b["jobs"][0]["overall_score"] = "95"           # wrong type
    b["jobs"][1]["scores"]["tools"]["score"] = 150  # out of range
    b["jobs"][2]["gates"]["geography"]["status"] = "maybe"
    b["jobs"][3]["unexpected"] = True               # additionalProperties
    assert set(validate_batch(b, cfg).item_errors) == {0, 1, 2, 3}


def test_bad_date_formats_are_enforced(cfg):
    b = good(cfg, 2)
    b["jobs"][0]["discovered_at"] = "yesterday"
    b["jobs"][1]["published_date"] = "2026-13-45"
    assert set(validate_batch(b, cfg).item_errors) == {0, 1}


def test_cross_field_checks(cfg):
    jobs = [consistent(job(i), cfg) for i in range(1, 6)]
    jobs[0]["salary"] = salary(minimum=5000, maximum=4000)
    jobs[1]["decision"] = "qualified"
    jobs[1]["overall_score"] = None
    jobs[2]["gates"]["geography"] = {"status": "pass", "evidence": None, "source_url": None}
    jobs[3]["scores"]["tools"]["not_applicable"] = True  # but score still set
    jobs[4]["salary"] = salary(kind="unknown")
    jobs[4]["salary"]["minimum"] = 100
    report = validate_batch(batch(jobs), cfg)
    assert set(report.item_errors) == {0, 1, 2, 3, 4}


def test_bytes_with_bom_parse(cfg):
    raw = "﻿" + json.dumps(good(cfg))
    assert validate_batch(raw.encode("utf-8"), cfg).item_errors == {}
