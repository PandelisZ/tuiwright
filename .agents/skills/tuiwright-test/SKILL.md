---
name: tuiwright-test
description: Write end-to-end tests for a terminal app (TUI or interactive CLI) with tuiwright. Use when the user asks to write, add or stub an E2E, UI or snapshot test for a terminal application, for example "test the help screen" or "add a test for the command palette". Covers looking at the app first, the test template, waits, mouse, snapshots and the full API.
---

# Writing a tuiwright test

tuiwright runs the real binary in a pseudo-terminal, sends real key and
mouse bytes, and checks the rendered screen from an async pytest test.
This skill describes version 0.4 or later. Check with
`uv run python -c "import tuiwright; print(tuiwright.__version__)"`; install
with `uv add --dev tuiwright`.

## 1. Look at the app before writing the test

Don't guess what the screen says. Start the app in the background and use it.
Every command prints the screen it led to:

```bash
uv run tuiwright run --cols 100 --rows 30 -- path/to/app
uv run tuiwright press ?
uv run tuiwright click "Settings"
uv run tuiwright close
```

Use the text you see for waits: labels and headings, not versions, clocks or
ids. The `tuiwright-drive` skill lists all commands.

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
   `click_text("Save")` or a locator to coordinates.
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

| `key_down("w")`, `key_up("w")`, `mouse_down(row, col)`, `mouse_up(row, col)` | Hold a key (only if the app asks for releases) or a button |
| `send(b"...")`, `signal("SIGTERM")` | Raw bytes; a signal |

| Locators | Sync to create; looked up each time they're used |
|---|---|
| `get_by_text("Save", regex=False, region=)` | |
| `get_by_style(fg="red", bold=True, region=)` | `get_by_style(reverse=True)` is usually the selected row |
| `get_by_link("https://...", regex=False, region=)` | Hyperlinks, by target |
| `.with_style(fg="green")`, `.on_row_of("x")`, `.after("x")`, `.before("x")`, `.or_(loc)` | Narrow down |
| `.first`, `.last`, `.nth(1)` | Pick one. `click` fails if several match. |
| `await .wait_for()`, `.wait_for_count(3)`, `.wait_for_gone()` | |
| `await .click()`, `.double_click()`, `.hover()`, `.drag_to(loc)` | Wait for the match first |
| `.matches()`, `.count()`, `.is_visible()` | Now, without waiting |

| Waits | |
|---|---|
| `wait_for_text(needle, region=, regex=False, timeout=)` | Returns the `re.Match` |
| `wait_for_text_gone(needle, region=, regex=False, timeout=)` | |
| `wait_for_mode("mouse", "paste")` | `mouse` `hover` `paste` `focus` `alt_screen` `app_cursor` `kitty_keyboard` |
| `wait_for_stable(quiet_ms=50, region=, timeout=)` | Nothing visible changed for that long |
| `wait_for_output("text")` | Also finds text that has scrolled off the top |
| `wait_for_title("x")`, `wait_for_clipboard()`, `wait_for_bell()` | Clipboard and bell: since the last input |
| `wait_for_cursor(row=, col=, hidden=, shape=)` | |
| `wait_for_predicate(lambda screen: ..., description="...", timeout=)` | Anything else |

| State | |
|---|---|
| `screen` | Property: an immutable `Screen`. Re-read it after every wait. |
| `screen.text`, `screen.row(0)`, `screen.find("x")`, `screen.contains("x")` | `find` returns positions you can click |
| `screen.cell(row, col)` | `.char .fg .bg .bold .dim .italic .underline .reverse .link` |
| `screen.mask(r"\d+ms", regex=True)` | A copy with the matches hidden, for snapshots |
| `screen.diff(later_screen)` | The rows that changed, as text |
| `region(title="Logs")` or `region(rows=(0, 1), cols=(0, 80))` | Sync. Has `text`, `row`, `find`, `contains`, `cell`. |
| `title`, `clipboard`, `bell_count`, `osc(9)` | What the app sent outside the grid |
| `full_text` | Property: scrolled-away rows, then the screen |
| `svg(out_path=)`, `png(out_path=)`, `save_trace("report.html")` | Sync. Screenshots, and a report of every step |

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
