"""Canonical URL edge cases (more in conformance/cases.v1.json)."""

from career_intel import dedup


def test_ipv6_host_keeps_brackets():
    assert dedup.canonical_url("https://[2001:db8::1]:8080/j?id=1") == "https://[2001:db8::1]:8080/j?id=1"
    assert dedup.canonical_url("https://[2001:DB8::1]/j") == "https://[2001:db8::1]/j"
