"""Test configuration ensuring the project package is importable without installation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _disable_cache_by_default(monkeypatch):
    """Prevent tests from writing shared cache data unless explicitly enabled."""

    monkeypatch.setenv("CONFLUENCE_CACHE_ENABLED", "false")
