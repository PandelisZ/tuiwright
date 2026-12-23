---
description: "Starting and stopping apps, the environment they see, exit codes, title, clipboard, and TuiConfig."
---

# Sessions

A `TuiSession` is one running TUI under one PTY. Most tests use one
session via the `tui` fixture; for multi-pane scenarios, use
`tui_factory`.

## Lifecycle

```python
async def test_thing(tui):
    # 1. start — spawn the binary, hook listeners
    await tui.start("myapp", env={"FOO": "bar"}, cols=120, rows=40)

    # 2. drive — input + waits
    await tui.wait_for_text("Ready")
    await tui.type("hello")

    # 3. assert
    assert "hello" in tui.screen.text

    # 4. stop — automatic when the fixture tears down
```

The `tui` fixture handles steps 1-end-of-test for you: it constructs
the session, yields it, then calls `await session.stop()` in cleanup.

## Starting

```python
await tui.start(
    cmd,                     # str (shlex-split) or list[str]
    *,
    env=None,                # variables to add; None as a value removes one
    inherit_env=True,        # False: pass only PATH, HOME, locale and env
    cwd=None,                # working dir
    cols=80,                 # terminal width
    rows=24,                 # terminal height
    cast_path=None,          # explicit cast file location
)
```

The string form runs through `shlex.split`, so `"myapp --flag arg"`
becomes `["myapp", "--flag", "arg"]`. Use the list form when arguments
contain spaces.

### Common environment knobs

| Var | Purpose |
|---|---|
| `TERM` | Always `xterm-256color`, whatever the host uses. Override if your app expects something specific. |
| `COLORTERM` | Always `truecolor`. Some apps gate true-colour output on this. |
| `PAGER` / `LESS` | Defaulted to safe values to prevent paging from breaking the layout. |

You can override any of these via `env={}` and they'll take precedence.

Variables describing the terminal you run the tests *from* (`TMUX`,
`TERM_PROGRAM`, `NO_COLOR`, `COLUMNS`, `KITTY_*`…) are not passed on, so a
test behaves the same in every terminal and in CI. Set them in `env` if the
app should see them. To control the rest:

```python
await tui.start("myapp", env={"AWS_PROFILE": None})      # remove one variable
await tui.start("myapp", env=my_env, inherit_env=False)  # only PATH, HOME, locale + my_env
```

## Beyond the screen

| Property | What it holds |
|---|---|
| `tui.title` | Window title (OSC 0/2) |
| `tui.clipboard` | Last text copied through the terminal (OSC 52) |
| `tui.bell_count` | Number of bells |
| `tui.osc(code)` | Payloads of any other OSC sequence, e.g. notifications (`9`) |
| `tui.full_text` | Rows that scrolled off the top, then the screen |
| `tui.exit_code` | Exit code, `-N` for signal N, `None` while running |

`tuiwright` also answers terminal queries (cursor position, device
attributes, colours, keyboard protocol) so apps don't sit in a detection
timeout. Set `TuiConfig(answer_queries=False)` to imitate a terminal that
stays silent.

## Stopping

```python
exit_status = await tui.stop(timeout=2.0)
```

To test that the app quits by itself, use
[`wait_for_exit`](waiting.md#wait_for_exit) instead. `stop` returns 0 when it
had to end the app.

Sequence:

1. Send `SIGTERM`.
2. Wait up to `timeout` seconds for the child to exit.
3. If still alive, send `SIGKILL`.
4. Close the PTY and recorder.

The fixture calls this for you with the default timeout. Override
explicitly only when you know the app needs more shutdown grace.

## Context manager

For one-off scripts (not pytest), use the async context manager:

```python
import asyncio
from tuiwright import TuiSession, TuiConfig


async def main():
    async with TuiSession(TuiConfig(cols=120, rows=40)) as tui:
        await tui.start("myapp")
        await tui.wait_for_text("Ready")
        await tui.type("hello")


asyncio.run(main())
```

## Multiple sessions

```python
async def test_two_panes(tui_factory):
    left = tui_factory()
    right = tui_factory()

    await left.start("myapp", cols=80, rows=24)
    await right.start("myapp", cols=80, rows=24)

    await left.wait_for_text("Ready")
    await right.wait_for_text("Ready")

    # both are independent; the fixture stops both on teardown
```

## What lives on `TuiSession`

| Property | Use |
|---|---|
| `tui.screen` | The current screen, as an immutable snapshot |
| `tui.alive` | `True` until the child exits |
| `tui.cast_path` | Path to the live asciinema cast file |
| `tui.config` | The active `TuiConfig` |

| Method | Use |
|---|---|
| `tui.start(...)` | Spawn |
| `tui.stop(...)` | Graceful shutdown |
| `tui.press(key)` | One key event ([reference](../input/keys.md)) |
| `tui.type(text)` | Plain text input |
| `tui.paste(text)` | Bracketed paste |
| `tui.click_text(text)` | Wait for text, then click it |
| `tui.click / scroll / drag / hover(...)` | [Mouse](../input/mouse.md) |
| `tui.resize(cols, rows)` | TIOCSWINSZ + SIGWINCH |
| `tui.focus(in_=)` | Focus in/out |
| `tui.wait_for_text(...)` | [See Waiting](waiting.md) |
| `tui.wait_for_text_gone(...)` | Wait until text disappears |
| `tui.wait_for_mode(...)` | Wait for mouse, paste or other support |
| `tui.wait_for_exit()` | Wait for the app to quit; returns its exit code |
| `tui.wait_for_predicate(...)` | Custom condition |
| `tui.wait_for_stable(...)` | Settle on no-change |
| `tui.region(title=, rows=, cols=)` | [Screen subview](screens.md) |
| `tui.assert_region(...)` | Convenience assertion |
| `tui.get_by_text / get_by_style / get_by_link(...)` | [Locators](../guides/locators.md) |
| `tui.key_down / key_up / mouse_down / mouse_up(...)` | Hold a key or button |
| `tui.send(bytes)`, `tui.signal("SIGTERM")` | Raw input; signals |
| `tui.png()`, `tui.svg()` | [Screenshots](../snapshots/png.md) |
| `tui.save_trace(path)` | [Report](../guides/reports.md) of every step so far |

## Configuration

Set options for one test with the `@pytest.mark.tui` marker, or change the
`TuiConfig` from the `tui_config` fixture.

```python
@pytest.mark.tui(cols=140, rows=44, timeout=15, strict_mouse=True)
async def test_strict(tui):
    ...
```

Defaults:

```python
TuiConfig(
    cols=80,
    rows=24,
    default_timeout=5.0,
    poll_interval=0.02,
    stable_quiet_ms=50,
    cast_dir=None,           # tempdir per session
    strict_mouse=False,      # warn instead of raise
    answer_queries=True,     # reply to terminal queries
    scrollback=10_000,       # rows kept after they scroll off the top
)
```
