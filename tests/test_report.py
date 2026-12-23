"""The report written for a failing test."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tuiwright import TuiSession, TuiTimeoutError


def data_of(report: Path) -> Any:
    found = re.search(r'<script id="data"[^>]*>(.*?)</script>', report.read_text(encoding="utf-8"), re.S)
    assert found is not None
    return json.loads(found[1])


async def test_steps_and_screens(tui: TuiSession, demo_cmd: list[str], tmp_path: Path) -> None:
    await tui.start(demo_cmd, cols=60, rows=10, env={"TOKEN": "hunter2"})
    await tui.wait_for_text("Ready")
    await tui.get_by_text("Events:").click()
    await tui.press("ctrl+s")
    await tui.wait_for_text("Saved")
    with pytest.raises(TuiTimeoutError):
        await tui.wait_for_text("Nope", timeout=0.05)

    report = tui.save_trace(tmp_path / "out" / "trace", error="It broke")
    data = data_of(report)
    calls = [step["call"] for step in data["steps"]]
    # The click a locator makes, and the wait inside it, are one step.
    assert calls[1:] == [
        "wait_for_text('Ready')",
        "click(text 'Events:')",
        "press('ctrl+s')",
        "wait_for_text('Saved')",
        "wait_for_text('Nope', timeout=0.05)",
    ]
    assert data["steps"][4]["text"].startswith("Saved")
    assert data["steps"][5]["error"].startswith("TuiTimeoutError: timed out")
    assert len(data["rows"]) < 5 * 10  # rows are shared between steps

    text = report.with_suffix(".md").read_text(encoding="utf-8")
    assert "It broke" in text
    assert "`wait_for_text('Nope', timeout=0.05)`" in text
    assert "**failed**" in text
    assert "- Ready\n     + Saved" in text
    for path in (report, report.with_suffix(".md")):
        assert "hunter2" not in path.read_text(encoding="utf-8")


async def test_terminal_output_cannot_break_out(
    tui: TuiSession, script_cmd: Callable[[str], list[str]], tmp_path: Path
) -> None:
    evil = "</script><img src=x onerror=1>"
    await tui.start(script_cmd(f"print({evil!r}); print('```')"))
    await tui.wait_for_exit()
    report = tui.save_trace(tmp_path / "t.html", error=evil)
    source = report.read_text(encoding="utf-8")
    assert "<img" not in source
    assert evil in data_of(report)["steps"][-1]["text"]
