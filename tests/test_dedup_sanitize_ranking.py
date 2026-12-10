from career_intel import dedup
from career_intel.mock import job
from career_intel.ranking import rank, seniority_level
from career_intel.sanitize import clean_text, md_escape, safe_url
from career_intel.views import export_rows


# ---- dedup ---------------------------------------------------------------
def test_canonical_url_strips_tracking_and_noise():
    a = dedup.canonical_url("https://WWW.Example.com/jobs/123/?utm_source=x&gh_src=y#apply")
    b = dedup.canonical_url("https://example.com/jobs/123")
    assert a == b


def test_canonical_url_keeps_meaningful_query():
    a = dedup.canonical_url("https://example.com/job?id=1")
    b = dedup.canonical_url("https://example.com/job?id=2")
    assert a != b


def test_company_normalisation():
    assert dedup.normalise_company("Contoso Cloud GmbH") == dedup.normalise_company("contoso cloud")
    assert dedup.normalise_company("Pampa Digital Ltda.") == "pampa digital"


def test_ats_key_includes_provider_and_company():
    a = job(ats_id="123", ats_provider="greenhouse", company="Alpha")
    b = job(ats_id="123", ats_provider="lever", company="Alpha")
    c = job(ats_id="123", ats_provider="greenhouse", company="Beta")
    keys = {dedup.ats_key(x) for x in (a, b, c)}
    assert len(keys) == 3
    assert dedup.ats_key(job(ats_id=None)) is None


# ---- sanitize --------------------------------------------------------------
def test_safe_url():
    assert safe_url("https://example.com/a") == "https://example.com/a"
    for bad in ("javascript:alert(1)", "data:text/html,x", "ftp://example.com",
                "https://", "https://user:pw@example.com", "https://exa mple.com", None, 5):
        assert safe_url(bad) is None, bad


def test_clean_text_strips_html_and_controls():
    out = clean_text("<script>alert(1)</script>Hello‮ &amp; bye")
    assert "<" not in out and "‮" not in out
    assert "Hello" in out and "& bye" in out


def test_md_escape_neutralises_links():
    assert "](" not in md_escape("[click](javascript:alert(1))")


def test_csv_export_neutralises_formulas():
    row = {"title": "=HYPERLINK(\"x\")", "company": "+cmd", "sources": ["A"], "score": "95"}
    out = export_rows([row])[0]
    assert out["title"].startswith("'=")
    assert out["company"].startswith("'+")


# ---- ranking ---------------------------------------------------------------
def test_seniority_inference():
    assert seniority_level({"title": "SEO Director"}) == "director"
    assert seniority_level({"title": "Head of Growth"}) == "head"
    assert seniority_level({"title": "Senior Manager, SEO"}) == "senior_manager"
    assert seniority_level({"title": "Senior SEO Strategist"}) == "senior_ic"
    assert seniority_level({"title": "SEO Lead"}) == "lead"
    assert seniority_level({"title": "Marketer", "seniority_level": "manager"}) == "manager"


def _row(region, level="manager", score="95", domestic=False, date="2026-12-01"):
    return {"employer_region": region, "seniority_level": level, "score": score,
            "domestic_only": domestic, "pay_confidence": "high", "published_date": date}


def test_region_boost_us_eu_first_brazil_last_without_touching_score():
    rows = [_row("brazil", domestic=True, score="99"), _row("latam", score="97"),
            _row("eu", score="92"), _row("us", score="91")]
    ranked = rank(rows)
    assert [r["employer_region"] for r in ranked] == ["eu", "us", "latam", "brazil"]
    assert ranked[-1]["score"] == "99"  # score preserved, only order changes


def test_seniority_beats_region():
    ranked = rank([_row("us", level="senior_ic"), _row("latam", level="director")])
    assert ranked[0]["seniority_level"] == "director"


def test_recency_tiebreak():
    ranked = rank([_row("us", date="2026-11-01"), _row("us", date="2026-12-09")])
    assert ranked[0]["published_date"] == "2026-12-09"
