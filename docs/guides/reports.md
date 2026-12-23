---
description: "Step through a failed test in the browser, or give the Markdown version to a coding agent."
---

# Read a failure report

When a test fails, tuiwright writes a report of every step it took and the
screen after each one. The path is in pytest's output:

```
------------------------------ tuiwright session -------------------------------
report: /tmp/pytest-of-you/pytest-3/test_theme0/test_theme-f2b16df2.html
for coding agents: /tmp/pytest-of-you/pytest-3/test_theme0/test_theme-f2b16df2.md
```

## In the browser

The `.html` file is self-contained: open it from disk, or download it from CI.
It opens on the step that failed. Use the up and down keys to move through the
others. A yellow mark shows which rows changed in a step, and pointing at the
screen shows the row and column.

## For a coding agent

The `.md` file has the error, the last screen, and each step with only the rows
it changed. It is short enough to read in full, which makes it a better thing
to hand to an agent than a log.

## Where reports go

| Flag | |
|---|---|
| `--tui-trace=retain-on-failure` | The default: keep reports and recordings of failed tests |
| `--tui-trace=on` | Keep them for every test |
| `--tui-trace=off` | Write nothing |
| `--tui-trace-dir=DIR` | Put them in `DIR` instead of pytest's temporary directory |

In CI, set the directory and [upload it](ci.md).

Outside pytest, call `tui.save_trace("report.html")` at any time.

!!! warning "Reports contain what was typed and shown"

    The value of `env` is left out, but text a test types and everything on
    the screen is in the report. Use throwaway credentials in tests.
