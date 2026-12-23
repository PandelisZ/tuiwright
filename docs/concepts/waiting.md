---
description: "Every wait_for_* method, when to use which, and why tests should never sleep."
---

# Wait for the app

The #1 cause of flaky TUI tests is `asyncio.sleep(N)`. `tuiwright` has
primitives that replace every legitimate use of `sleep`. **Learn
these; use nothing else.**

!!! danger "Don't do this"

    ```python
    await tui.press("ctrl+s")
    await asyncio.sleep(0.5)                 # ← flake factory
    assert "Saved" in tui.screen.text
    ```

!!! success "Do this"

    ```python
    await tui.press("ctrl+s")
    await tui.wait_for_text("Saved")         # ← deterministic
    ```

## `wait_for_text`

Polls until a substring or regex appears.

```python
await tui.wait_for_text("Ready")
await tui.wait_for_text("Ready", timeout=10)
await tui.wait_for_text(r"v\d+\.\d+", regex=True)
await tui.wait_for_text("error", region="Logs")
```

Returns the `re.Match` object so you can extract groups:

```python
match = await tui.wait_for_text(r"id=(\w+)", regex=True)
job_id = match.group(1)
```

`region` also takes a box title, which doesn't have to be on screen yet:

```python
await tui.wait_for_text("Themes", region="Settings")
```

On timeout, the error includes a full dump of the last screen so you
can see exactly what the app rendered. If the app exits first, the wait
fails immediately with `TuiExitedError` (a `TuiTimeoutError`) and the exit
code, rather than using up the timeout.

## `wait_for_text_gone`

```python
await tui.press("escape")
await tui.wait_for_text_gone("Settings")
```

The text must stay gone for `stable_quiet_ms`, so a redraw that briefly
clears the screen doesn't count.

## `wait_for_mode`

Waits until the app has enabled terminal modes, so that input isn't sent
too early:

```python
await tui.wait_for_mode("mouse", "paste")
```

Names: `mouse`, `hover`, `paste`, `focus`, `alt_screen`, `app_cursor`,
`kitty_keyboard`, or a DEC private mode number. `tui.mode_enabled(name)`
checks without waiting.

## `wait_for_exit`

Returns the exit code. It is `-N` if signal N killed the app, so a crash
is never mistaken for a clean exit:

```python
await tui.press("q")
assert await tui.wait_for_exit() == 0
```

## Title, clipboard, bell and cursor

```python
await tui.wait_for_title("Inbox")               # contains; regex=True for a pattern
copied = await tui.wait_for_clipboard()         # copied since the last input
await tui.wait_for_clipboard("hello")           # the clipboard contains this
await tui.wait_for_bell()                       # rang since the last input
await tui.wait_for_cursor(row=4, shape="bar")   # also col= and hidden=
```

## `wait_for_output`

Some apps print into the normal terminal and let old lines scroll away.
`wait_for_output` finds text even after it has left the screen:

```python
await tui.wait_for_output("Compiled 212 crates", timeout=60)
print(tui.full_text)       # everything, scrolled away or not
```

## `wait_for_predicate`

For conditions that aren't a text match:

```python
await tui.wait_for_predicate(
    lambda screen: screen.cursor.row == 10,
    timeout=3,
    description="cursor reaches row 10",
)
```

The predicate is called with the current `Screen`. It can be sync or
return an awaitable.

Use this for:

- Cursor position checks
- Cell-attribute checks ("the OK button should turn green")
- Cross-region invariants ("all error rows should have a ✗ in col 0")
- State outside the screen, such as `tui.osc(9)`

## `wait_for_stable`

Returns when the visible screen has not changed for `quiet_ms`.

```python
await tui.wait_for_stable(quiet_ms=100)
await tui.wait_for_stable(quiet_ms=200, timeout=3)
```

Pass `region` to ignore an animation or clock elsewhere:

```python
await tui.wait_for_stable(region="Files")
```

On timeout the error shows the last rows that changed.

Use this:

- **After startup**, to make sure the entire first frame has been
  drawn (the bottom status bar often paints last):

    ```python
    await tui.wait_for_text("Ready")
    await tui.wait_for_stable(quiet_ms=150)
    # now safe to assert on any part of the screen
    ```

- **Between rapid input bursts**, because many TUIs process one event
  per render tick:

    ```python
    await tui.press("down")
    await tui.wait_for_stable(quiet_ms=80)
    await tui.press("enter")
    ```

- **Before snapshotting**, so the captured screen is stable:

    ```python
    await tui.wait_for_stable(quiet_ms=200)
    assert tui.screen == screen_snapshot
    ```

## How polling works

Internally, every `wait_for_*` uses the same loop:

1. Check the condition.
2. If true → return.
3. If timeout exceeded → raise `TuiTimeoutError` with the last screen.
4. Otherwise → wait on a "screen changed" event with a short backoff
   (default 20 ms), then loop.

The "screen changed" event fires every time bytes arrive from the PTY.
So the loop is event-driven, not a fixed sleep — you typically wake up
the same millisecond the data arrives.

## Tuning the poll interval

The default poll interval (20 ms) is right for almost every test. You
can change it per-session:

```python
from tuiwright import TuiConfig, TuiSession

session = TuiSession(TuiConfig(poll_interval=0.005))   # 5 ms polls
```

If a test needs this to pass, it is probably missing a wait.

## `TuiTimeoutError`

When a wait times out, you get:

```
TuiTimeoutError: timed out after 5.0s waiting for text 'Saved'.
command: myapp notes.txt (running)
terminal: 80x24, modes [1000, 1006, 1049, 2004]
cast: /tmp/pytest-of-you/pytest-3/test_save0/session-3de479067009.cast
--- last screen ---
╭ Overwrite notes.txt? ────╮
│  Yes      No             │
╰──────────────────────────╯
--- end ---
```

Read the screen. The answer is usually right there: a modal you
didn't dismiss, a status that says "loading", a popup the test didn't
account for.

## Common timeout situations

??? question "I'm waiting for text that's clearly on screen"

    It may be wrapped over two lines, or outside the `region` you gave.
    Or you read the region's text once, before the screen changed. Let
    `wait_for_text` look it up instead:

    ```python
    # bad: the text was read once and never again
    text = tui.region(title="Logs").text
    assert "done" in text

    # good: looked up again on every poll
    await tui.wait_for_text("done", region="Logs")
    ```

??? question "I'm waiting for the app to exit"

    ```python
    await tui.wait_for_exit()
    ```

??? question "My snapshot tests are flaky"

    Add a `wait_for_stable` before the assertion. Cursor position
    twitches are the most common culprit (the cursor is part of the
    snapshot header).
