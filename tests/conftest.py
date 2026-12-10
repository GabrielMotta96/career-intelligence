"""Shared fixtures. Tests use only the non-private example config and fictional mock data."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from career_intel.config import load_config  # noqa: E402
from career_intel.repository import Repository  # noqa: E402


@pytest.fixture(scope="session")
def cfg():
    return load_config(ROOT / "config" / "preferences.example.json")


@pytest.fixture
def repo():
    return Repository()


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch):
    """Tests never see real backend settings from the shell or .env."""
    for name in ("CI_BACKEND", "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_SECRET_KEY",
                 "CI_OWNER_USER_ID", "CI_STORE_PATH", "CI_PREFERENCES_PATH"):
        monkeypatch.delenv(name, raising=False)
