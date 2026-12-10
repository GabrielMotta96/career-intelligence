"""Headless smoke tests for every dashboard page against a seeded MOCK store."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from career_intel.ingest import ingest_batch
from career_intel.repository import Repository

ROOT = Path(__file__).resolve().parent.parent
PAGES = ["page_overview", "page_jobs", "page_detail", "page_review", "page_applications",
         "page_sources", "page_import_export"]


def _run_page(root: str, page: str) -> None:
    import importlib
    import sys

    sys.path.insert(0, root)
    app = importlib.import_module("dashboard.app")
    getattr(app, page)()


@pytest.fixture
def seeded_store(cfg, tmp_path, monkeypatch):
    store = tmp_path / "store.json"
    repo = Repository(store)
    for name in ("batch_mock_001.json", "batch_mock_002.json"):
        ingest_batch((ROOT / "samples" / name).read_bytes(), repo, cfg)
    monkeypatch.setenv("CI_STORE_PATH", str(store))
    return store


def _app(page: str) -> AppTest:
    return AppTest.from_function(_run_page, args=(str(ROOT), page), default_timeout=60)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders_without_exceptions(seeded_store, page):
    at = _app(page).run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.title


@pytest.mark.parametrize("page", PAGES)
def test_empty_state(tmp_path, monkeypatch, page):
    monkeypatch.setenv("CI_STORE_PATH", str(tmp_path / "missing.json"))
    at = _app(page).run()
    assert not at.exception, [e.message for e in at.exception]


@pytest.mark.parametrize("page", PAGES)
def test_corrupt_store_shows_error_not_crash(tmp_path, monkeypatch, page):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("CI_STORE_PATH", str(bad))
    at = _app(page).run()
    assert not at.exception, [e.message for e in at.exception]
    assert at.error


def test_overview_counts(seeded_store):
    at = _app("page_overview").run()
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Qualified"] == "8"
    assert metrics["Review"] == "4"


def test_malicious_description_rendered_as_plain_text(seeded_store):
    at = _app("page_detail").run()
    repo = Repository(seeded_store)
    target = next(j["id"] for j in repo.jobs().values() if j["company"] == "Mosaic Signal Co")
    at.selectbox[0].select(target).run()
    assert "Mosaic Signal" in at.subheader[0].value or at.text
    assert not at.exception
    rendered = " ".join(m.value for m in at.markdown)
    assert "<script>" not in rendered
