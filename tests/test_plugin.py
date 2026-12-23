"""The pytest plugin, exercised by running pytest inside pytest."""

from __future__ import annotations

import sys

import pytest

APP = f"[{sys.executable!r}, '-c', 'import time; print(\"hello\", flush=True); time.sleep(30)']"


@pytest.fixture
def run(pytester: pytest.Pytester):  # type: ignore[no-untyped-def]
    pytester.makeini("[pytest]\nasyncio_mode = auto\n")

    def _run(body: str, *args: str) -> pytest.RunResult:
        pytester.makepyfile(f"import pytest\nAPP = {APP}\n{body}")
        return pytester.runpytest_subprocess(*args)

    return _run


def test_failure_report_shows_the_screen(run, pytester: pytest.Pytester) -> None:  # type: ignore[no-untyped-def]
    result = run(
        """
async def test_it(tui):
    await tui.start(APP)
    await tui.wait_for_text("hello")
    assert "goodbye" in tui.screen.row(0)
"""
    )
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(
        ["*tuiwright session*", "command: *(running)", "cast: *.cast", "--- last screen ---", "hello"]
    )


def test_cast_survives_a_failing_setup_fixture(run, pytester: pytest.Pytester) -> None:  # type: ignore[no-untyped-def]
    result = run(
        """
import pytest_asyncio

@pytest_asyncio.fixture
async def app(tui):
    await tui.start(APP)
    await tui.wait_for_text("never", timeout=0.2)

async def test_it(app):
    pass
""",
        "--tui-trace-dir=traces",
    )
    result.assert_outcomes(errors=1)
    assert list(pytester.path.glob("traces/*.cast"))


def test_unknown_marker_argument_is_an_error(run) -> None:  # type: ignore[no-untyped-def]
    result = run(
        """
@pytest.mark.tui(colz=100)
async def test_it(tui):
    pass
"""
    )
    assert result.ret != 0
    result.stdout.fnmatch_lines(["*unsupported arguments*colz*"])


def test_screen_snapshot_fixture(run) -> None:  # type: ignore[no-untyped-def]
    body = """
async def test_it(tui, screen_snapshot):
    await tui.start(APP, cols=20, rows=3)
    await tui.wait_for_text("hello")
    assert tui.screen.mask(r"l+", regex=True) == screen_snapshot
"""
    run(body, "--snapshot-update").assert_outcomes(passed=1)
    run(body).assert_outcomes(passed=1)


def test_public_exports() -> None:
    import tuiwright

    for name in tuiwright.__all__:
        assert getattr(tuiwright, name) is not None
    with pytest.raises(AttributeError):
        _ = tuiwright.nope  # type: ignore[attr-defined]
