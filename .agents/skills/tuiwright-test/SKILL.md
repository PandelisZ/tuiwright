---
name: tuiwright-test
description: Write end-to-end tests for a terminal app (TUI or interactive CLI) with tuiwright. Use when the user asks to write, add or stub an E2E, UI or snapshot test for a terminal application, for example "test the help screen" or "add a test for the command palette". Covers looking at the app first, the test template, waits, mouse, snapshots and the full API.
---

# Writing a tuiwright test

tuiwright runs the real binary in a pseudo-terminal, sends real key and
mouse bytes, and checks the rendered screen from an async pytest test.
This skill describes version 0.3 or later. Check with
`uv run python -c "import tuiwright; print(tuiwright.__version__)"`; install
with `uv add --dev tuiwright`.

## 1. Look at the app before writing the test

Don't guess what the screen says. Run the app and print it:

```bash
uv run python - <<'PY'
import asyncio
from tuiwright import TuiSession

async def main():
    async with TuiSession() as tui:
        await tui.start(["path/to/app"], cols=100, rows=30)
        await tui.wait_for_stable(quiet_ms=300)
        print(tui.screen.text)
        print("modes:", sorted(tui.screen.modes), "kitty:", tui.mode_enabled("kitty_keyboard"))

        await tui.press("?")                    # the step you want to test
        before = tui.screen
        await tui.wait_for_stable(quiet_ms=300)
        print(before.diff(tui.screen) or tui.screen.text)

asyncio.run(main())
PY
```

Use the text you see for waits: labels and headings, not versions, clocks
or ids. If the app never settles, pass `region="Box title"` to
`wait_for_stable`, or replace it with `wait_for_text`.

## 2. Write the test

Reuse fixtures from the project's `conftest.py` (binary path, environment)
if there are any.

```python
async def test_new_task_appears_in_the_list(tui):
    await tui.start(["path/to/app"], cols=100, rows=30)
    await tui.wait_for_text("n new")                  # the last thing drawn at startup

    await tui.press("n")
    await tui.wait_for_text("Title", region="New task")
    await tui.type("Buy milk")
    await tui.press("enter")

    await tui.wait_for_text_gone("New task")
    await tui.wait_for_text("Buy milk", region="Tasks")
```

This needs `asyncio_mode = "auto"` under `[tool.pytest.ini_options]`.
Without it, put `pytestmark = pytest.mark.asyncio` at the top of the file.

## Rules

1. **Never `asyncio.sleep` to wait for the app.** Every action is followed by
   a wait for its visible effect.
2. **A wait is an assertion.** `await tui.wait_for_text("Saved")` fails with
   the whole screen in the error. Don't follow it with
   `assert "Saved" in tui.screen.text`.
3. **Scope to a box** with `region="Title"` when the text could match
   elsewhere. The box doesn't have to exist yet.
4. **Closing something?** Wait for it to appear first, then use
   `wait_for_text_gone`. Text that was never there also counts as gone.
5. **Before mouse input**, `await tui.wait_for_mode("mouse")`. Prefer
   `click_text("Save")` to coordinates.
6. **Keep the user's environment out.** Pass `inherit_env=False` and a
   temporary `HOME` or `cwd` if the app reads config or credentials.
7. **Pin `cols` and `rows`** in every snapshot test.

## API

All methods on `tui` are async unless marked as a property or "sync".
Positions are `(row, col)` from 0. `timeout` is in seconds, 5 by default.

| Start and stop | |
|---|---|
| `start(cmd, env=, inherit_env=True, cwd=, cols=80, rows=24)` | `cmd` is a list or a shell-style string. An `env` value of `None` removes that variable. |
| `wait_for_exit(timeout=)` | Returns the exit code, `-N` if signal N killed it |
| `alive`, `exit_code` | Properties |

| Input | |
|---|---|
| `press("ctrl+s", times=1, delay=0)` | `enter` `escape` `tab` `shift+tab` `backspace` `up` `pagedown` `f1`-`f20` `alt+x` |
| `type("text", delay=0)`, `paste("a\nb")` | `paste` is one bracketed paste if the app supports it |
| `click_text("Save", nth=0, region=, button="left", timeout=)` | Waits for the text, then clicks it |
| `click(row, col)`, `double_click(row, col)`, `hover(row, col)` | `button=` for clicks, `modifiers=("ctrl",)` for all |
| `drag(from_row, from_col, to_row, to_col)` | |
| `scroll(row, col, direction="down", lines=1)` | `up` `down` `left` `right` |
| `resize(cols, rows)`, `focus(in_=True)` | |

| Waits | |
|---|---|
| `wait_for_text(needle, region=, regex=False, timeout=)` | Returns the `re.Match` |
| `wait_for_text_gone(needle, region=, regex=False, timeout=)` | |
| `wait_for_mode("mouse", "paste")` | `mouse` `hover` `paste` `focus` `alt_screen` `app_cursor` `kitty_keyboard` |
| `wait_for_stable(quiet_ms=50, region=, timeout=)` | Nothing visible changed for that long |
| `wait_for_predicate(lambda screen: ..., description="...", timeout=)` | Anything else |

| State | |
|---|---|
| `screen` | Property: an immutable `Screen`. Re-read it after every wait. |
| `screen.text`, `screen.row(0)`, `screen.find("x")`, `screen.contains("x")` | `find` returns positions you can click |
| `screen.cell(row, col)` | `.char .fg .bg .bold .italic .underline .reverse` |
| `screen.mask(r"\d+ms", regex=True)` | A copy with the matches hidden, for snapshots |
| `screen.diff(later_screen)` | The rows that changed, as text |
| `region(title="Logs")` or `region(rows=(0, 1), cols=(0, 80))` | Sync. Has `text`, `row`, `find`, `contains`, `cell`. |
| `title`, `clipboard`, `bell_count`, `osc(9)` | What the app sent outside the grid |

## Snapshots

Use one for a layout that should not change, not as the only check of a flow.

```python
async def test_settings_layout(tui, screen_snapshot):
    await tui.start(["path/to/app"], cols=100, rows=30)
    await tui.press("ctrl+p")
    await tui.wait_for_text("Theme", region="Settings")
    await tui.wait_for_stable(quiet_ms=200)
    assert tui.screen.mask(r"v\d+\.\d+\.\d+", regex=True) == screen_snapshot
```

Create the file with `uv run pytest path/to/test.py --snapshot-update`, read
it to check that it shows what you expect, and commit it.

## Before you report it done

- Run the new test five times: `for i in 1 2 3 4 5; do uv run pytest path/to/test.py -q || break; done`
- Break the expectation once and confirm that the test fails.
- If it's flaky or hangs, use the `tuiwright-debug` skill.

Full documentation for agents: https://pandelisz.github.io/tuiwright/llms.txt
