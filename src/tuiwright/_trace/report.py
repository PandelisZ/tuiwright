"""Turns a session's step log into a report: HTML for people, Markdown for agents."""

from __future__ import annotations

import json
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from tuiwright._render import BACKGROUND, CELL_HEIGHT, CELL_WIDTH, svg_cursor, svg_row
from tuiwright.screen import Cell, Screen

if TYPE_CHECKING:
    from tuiwright._trace.steps import Step
    from tuiwright.session import TuiSession

_TEMPLATE: Final = Path(__file__).with_name("report.html")
_MAX_DIFF_LINES: Final = 40


def write_report(session: TuiSession, path: Path, *, error: str | None) -> Path:
    """Write ``path`` as HTML and the same name with ``.md`` as Markdown."""
    session._log.settle(session.screen)
    path = path.with_suffix(".html")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_html(session, error), encoding="utf-8")
    path.with_suffix(".md").write_text(_markdown(session, error), encoding="utf-8")
    return path


# -- HTML ------------------------------------------------------------------------


def _html(session: TuiSession, error: str | None) -> str:
    rows: dict[tuple[Cell, ...], int] = {}
    steps = [_step_data(step, rows) for step in session._log.steps]
    data = {
        "steps": steps or [{"call": "(no steps)", "at": 0, "took": 0, **_frame(session.screen, rows)}],
        "rows": [svg_row(row) for row in rows],
        "cell": [CELL_WIDTH, CELL_HEIGHT],
        "background": BACKGROUND,
    }
    # "</script>" in terminal output must not end the script element.
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    facts = "".join(f"<div>{escape(line)}</div>" for line in session._facts())
    note = f"<p>{session._log.dropped} earlier steps are not shown.</p>" if session._log.dropped else ""
    return (
        _TEMPLATE.read_text(encoding="utf-8")
        .replace("@TITLE@", escape(_title(session)))
        .replace("@FACTS@", facts + note)
        .replace("@ERROR@", f"<pre class=error>{escape(_without_state(error))}</pre>" if error else "")
        .replace("@DATA@", payload)  # last: it can contain anything
    )


def _step_data(step: Step, rows: dict[tuple[Cell, ...], int]) -> dict[str, Any]:
    assert step.screen is not None
    data = {"call": step.call, "at": round(step.started, 3), "took": round(step.duration, 3)}
    if step.error:
        data["error"] = step.error.split("\n")[0]
    return data | _frame(step.screen, rows)


def _frame(screen: Screen, rows: dict[tuple[Cell, ...], int]) -> dict[str, Any]:
    # Most rows are the same from one step to the next, so store each once.
    return {
        "size": [screen.cols, screen.rows],
        "rows": [rows.setdefault(row, len(rows)) for row in screen.cells],
        "cursor": svg_cursor(screen),
        "text": screen.text,
    }


def _title(session: TuiSession) -> str:
    return session.name or Path(session._argv[0]).name if session._argv else "tuiwright"


# -- Markdown ----------------------------------------------------------------------


def _markdown(session: TuiSession, error: str | None) -> str:
    out = [f"# {_title(session)}", *(f"- {fact}" for fact in session._facts()), ""]
    if error:
        out += ["## Error", "", _fence(_without_state(error)), ""]
    out += ["## Last screen", "", _fence(session.screen.text.rstrip("\n")), "", "## Steps", ""]
    out.append("Each step shows the rows that changed since the one before it.\n")
    if session._log.dropped:
        out.append(f"{session._log.dropped} earlier steps are not shown.\n")
    before: Screen | None = None
    for i, step in enumerate(session._log.steps, session._log.dropped + 1):
        assert step.screen is not None
        failed = " **failed**" if step.error else ""
        out.append(f"{i}. `{step.call}` at {step.started:.2f}s, took {step.duration:.2f}s{failed}")
        changes = step.screen.text.strip("\n") if before is None else before.diff(step.screen)
        if changes:
            # "-" with nothing after it: the row was empty before.
            shown = [line for line in changes.split("\n") if line != "  - "]
            out += ["", _indent(_fence(_limit("\n".join(shown))))]
        before = step.screen
    return "\n".join(out) + "\n"


def _without_state(error: str) -> str:
    """Drop the session state from a wait error; the report has it already."""
    head, found, _ = error.partition("\ncommand: ")
    return head if found and "--- last screen ---" in error else error


def _limit(text: str) -> str:
    lines = text.split("\n")
    if len(lines) <= _MAX_DIFF_LINES:
        return text
    more = len(lines) - _MAX_DIFF_LINES
    return "\n".join([*lines[:_MAX_DIFF_LINES], f"... {more} more lines"])


def _fence(text: str) -> str:
    ticks = "```"
    while ticks in text:
        ticks += "`"
    return f"{ticks}text\n{text}\n{ticks}"


def _indent(text: str) -> str:
    return "\n".join(f"   {line}" for line in text.split("\n")) + "\n"
