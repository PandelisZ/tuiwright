"""pytest integration: ``tui`` fixture, CLI flags, and marker support.

Registered via the ``pytest11`` entry-point in ``pyproject.toml``, so
installing the package is enough — no ``conftest.py`` boilerplate needed.

Usage in tests::

    async def test_thing(tui, screen_snapshot):
        await tui.start("myapp")
        await tui.wait_for_text("Ready")
        assert tui.screen == screen_snapshot

``screen_snapshot`` is syrupy's ``snapshot`` with the cell-grid extension
applied; use ``snapshot(extension_class=PNGSnapshotExtension)`` for pixels.

CLI flags:
  --tui-trace=on|retain-on-failure|off  (default: retain-on-failure)
      Keep the recording (.cast) and the step-by-step report (.html, and .md
      for coding agents) after the test.
  --tui-cols, --tui-rows
      Default terminal dimensions for every session.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from syrupy.assertion import SnapshotAssertion

from tuiwright._snapshot import PNGSnapshotExtension, ScreenSnapshotExtension
from tuiwright.session import TuiConfig, TuiSession, TuiTimeoutError

_SESSIONS: pytest.StashKey[list[TuiSession]] = pytest.StashKey()

# @pytest.mark.tui keyword -> TuiConfig field.
_MARKER_FIELDS = {
    "cols": "cols",
    "rows": "rows",
    "timeout": "default_timeout",
    "strict_mouse": "strict_mouse",
    "answer_queries": "answer_queries",
}

_TRACE_MODES = ("on", "retain-on-failure", "off")


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("tuiwright")
    group.addoption(
        "--tui-trace",
        action="store",
        default="retain-on-failure",
        choices=_TRACE_MODES,
        help="When to keep recordings and step reports: on | retain-on-failure | off.",
    )
    group.addoption(
        "--tui-cols",
        action="store",
        type=int,
        default=80,
        help="Default terminal columns for sessions.",
    )
    group.addoption(
        "--tui-rows",
        action="store",
        type=int,
        default=24,
        help="Default terminal rows for sessions.",
    )
    group.addoption(
        "--tui-timeout",
        action="store",
        type=float,
        default=5.0,
        help="Default timeout (s) for wait_for_* calls.",
    )
    group.addoption(
        "--tui-trace-dir",
        action="store",
        default=None,
        help="Directory for recordings and reports (defaults to the test's tmp_path).",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "tui(cols=80, rows=24, timeout=5.0, strict_mouse=False, answer_queries=True): "
        "configure the tui session for this test",
    )


# -----------------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------------


@pytest.fixture
def tui_config(request: pytest.FixtureRequest) -> TuiConfig:
    """Per-test ``TuiConfig`` derived from CLI flags and the ``tui`` marker."""
    cfg = TuiConfig(
        cols=request.config.getoption("--tui-cols"),
        rows=request.config.getoption("--tui-rows"),
        default_timeout=request.config.getoption("--tui-timeout"),
    )
    marker = request.node.get_closest_marker("tui")
    if marker is not None:
        unknown = sorted(set(marker.kwargs) - set(_MARKER_FIELDS))
        if unknown or marker.args:
            raise pytest.UsageError(
                f"@pytest.mark.tui got unsupported arguments {[*marker.args, *unknown]}; "
                f"expected keywords {', '.join(_MARKER_FIELDS)}"
            )
        for name, value in marker.kwargs.items():
            setattr(cfg, _MARKER_FIELDS[name], value)
    return cfg


@pytest_asyncio.fixture
async def tui(
    request: pytest.FixtureRequest,
    tui_config: TuiConfig,
    tmp_path: Path,
) -> AsyncIterator[TuiSession]:
    """The primary fixture: a single ``TuiSession`` per test."""
    trace_mode = request.config.getoption("--tui-trace")
    trace_dir = request.config.getoption("--tui-trace-dir")
    cast_target = Path(trace_dir) if trace_dir else tmp_path
    tui_config.cast_dir = cast_target
    session = TuiSession(tui_config)
    session.name = request.node.name
    request.node.stash.setdefault(_SESSIONS, []).append(session)
    try:
        yield session
    finally:
        await session.stop()
        _handle_cast_retention(request, session, trace_mode)


@pytest_asyncio.fixture
async def tui_factory(
    request: pytest.FixtureRequest,
    tui_config: TuiConfig,
    tmp_path: Path,
) -> AsyncIterator[Callable[[], TuiSession]]:
    """For tests that need multiple sessions (e.g. multi-pane scenarios)."""
    trace_mode = request.config.getoption("--tui-trace")
    trace_dir = request.config.getoption("--tui-trace-dir")
    cast_target = Path(trace_dir) if trace_dir else tmp_path
    tui_config.cast_dir = cast_target
    sessions: list[TuiSession] = []

    def make() -> TuiSession:
        s = TuiSession(TuiConfig(**vars(tui_config)))
        s.name = f"{request.node.name}-{len(sessions) + 1}"
        sessions.append(s)
        request.node.stash.setdefault(_SESSIONS, []).append(s)
        return s

    try:
        yield make
    finally:
        for s in sessions:
            await s.stop()
            _handle_cast_retention(request, s, trace_mode)


@pytest.fixture
def screen_snapshot(snapshot: SnapshotAssertion) -> SnapshotAssertion:
    """``snapshot`` preconfigured for screens: ``tui.screen == screen_snapshot``."""
    return snapshot.use_extension(ScreenSnapshotExtension)


# -----------------------------------------------------------------------
# Internals
# -----------------------------------------------------------------------


def _handle_cast_retention(
    request: pytest.FixtureRequest, session: TuiSession, mode: str
) -> None:
    if mode == "off":
        _safe_unlink(session._cast_path)  # type: ignore[attr-defined]
        return
    reports = (getattr(request.node, f"rep_{when}", None) for when in ("setup", "call"))
    if any(rep is not None and rep.failed for rep in reports):
        return  # the report was written at the moment of failure
    if mode == "on":
        if session._argv:
            session.save_trace(session.cast_path)
        return
    _safe_unlink(session._cast_path)  # type: ignore[attr-defined]


def _safe_unlink(p: Path | None) -> None:
    if p is None:
        return
    try:
        p.unlink()
    except (FileNotFoundError, OSError):
        pass


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Any:
    outcome = yield
    rep = outcome.get_result()
    setattr(item, f"rep_{rep.when}", rep)
    if not rep.failed or rep.when == "teardown":
        return
    # Fixtures are still alive here, so this is what the terminal looked like
    # at the moment of failure.
    started = [s for s in item.stash.get(_SESSIONS, []) if s._argv]
    in_error = call.excinfo is not None and call.excinfo.errisinstance(TuiTimeoutError)
    for i, session in enumerate(started):
        name = "tuiwright session" + (f" {i + 1}" if len(started) > 1 else "")
        # Wait errors already carry the state of the session that failed.
        lines = [] if in_error else [session._describe()]
        if item.config.getoption("--tui-trace") != "off":
            error = call.excinfo.exconly() if call.excinfo is not None else None
            report = session.save_trace(session.cast_path, error=error)
            lines.append(f"report: {report}\nfor coding agents: {report.with_suffix('.md')}")
        if lines:
            rep.sections.append((name, "\n".join(lines)))


# -----------------------------------------------------------------------
# Re-exports — convenience so users can `from tuiwright.pytest_plugin import ...`
# -----------------------------------------------------------------------

__all__ = [
    "PNGSnapshotExtension",
    "ScreenSnapshotExtension",
    "TuiConfig",
    "TuiSession",
    "screen_snapshot",
    "tui",
    "tui_config",
    "tui_factory",
]
