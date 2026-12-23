"""Shared test fixtures."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

FIXTURES = Path(__file__).parent / "fixtures"
DEMO_APP = FIXTURES / "demo_app.py"


@pytest.fixture
def demo_cmd() -> list[str]:
    """argv for the demo TUI used by most session tests."""
    return [sys.executable, str(DEMO_APP)]


@pytest.fixture
def script_cmd() -> Callable[[str], list[str]]:
    """argv for a throwaway app given as Python source."""

    def make(source: str) -> list[str]:
        return [sys.executable, "-c", source]

    return make
