---
description: "Resizing the terminal, focus events and the terminal modes tuiwright tracks."
---

# Resize and focus

## Resize

`tui.resize(cols, rows)` changes the simulated terminal size. Under
the hood:

1. `ioctl(fd, TIOCSWINSZ, …)` on the PTY master — the kernel
   delivers `SIGWINCH` to the child's process group.
2. The internal `pyte.Screen` is resized to match so subsequent
   reads use the new geometry.
3. `TuiConfig.cols` / `rows` are updated for any downstream logic
   (snapshot dimensions, etc).

```python
await tui.resize(cols=120, rows=40)
await tui.wait_for_stable(quiet_ms=150)
assert tui.alive, "app should not crash on resize"
```

### Why `wait_for_stable` after resize

Apps typically re-render on resize. Without a settle, an assertion
right after `resize` might catch the screen mid-redraw.

### Rapid resize burst

Real users drag window corners — that produces a flood of SIGWINCH.
Test that your app survives it:

```python
for cols in (130, 120, 110, 100, 110, 120, 130, 140):
    await tui.resize(cols, 44)
await tui.wait_for_stable(quiet_ms=300)
assert tui.alive
```

### Tiny terminal

Most TUIs have a minimum viable size. They should degrade, not panic:

```python
await tui.resize(40, 10)            # below most minimums
await tui.wait_for_stable(quiet_ms=300)
assert tui.alive
```

### Original size

```python
await tui.start("myapp", cols=80, rows=24)
await tui.resize(120, 40)
# … do stuff …
await tui.resize(80, 24)            # restore
```

## Focus events

DEC mode 1004 makes the terminal send `\x1b[I` on focus-in and
`\x1b[O` on focus-out. Apps use this to pause animations, dim cursors,
or reload state on tab return.

```python
await tui.focus(in_=False)          # user clicked away
await tui.wait_for_text("paused")
await tui.focus(in_=True)           # user came back
await tui.wait_for_text("running")
```

### No-op if the app didn't ask for them

```python
async def test_focus(tui):
    await tui.start("myapp")
    await tui.wait_for_text("Ready")
    # If mode 1004 isn't on, focus() does nothing — no error.
    await tui.focus(in_=False)
```

For strict tests:

```python
await tui.wait_for_mode("focus")
await tui.focus(in_=False)
```

## DEC mode reference

`tui.screen.modes` holds the numbers of all modes the app has turned on.
`tui.mode_enabled(name)` and `await tui.wait_for_mode(name)` take a name or a
number:

| Code | What | Name |
|---|---|---|
| 1 | Application cursor keys | `app_cursor` |
| 1000 | Mouse clicks | `mouse` |
| 1002 | Mouse clicks and drags | `mouse` |
| 1003 | All mouse movement | `mouse`, `hover` |
| 1004 | Focus events | `focus` |
| 1006 | SGR mouse encoding | – |
| 1049 | Alternate screen | `alt_screen` |
| 2004 | Bracketed paste | `paste` |

`mouse` is on if any of 1000, 1002 or 1003 is. `kitty_keyboard` works too,
though it isn't one of these numbered modes.
