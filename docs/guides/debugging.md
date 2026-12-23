---
description: "Find the cause of a flaky, hanging or failing test, starting from the symptom."
---

# Debug a failing test

Start with the screen in the failure report. It usually shows the cause.
If not, find your symptom below.

## 1. Read the screen dump

Every failed test reports a [step-by-step report](reports.md), the command, whether the app was still running,
the **full last screen**, and a recording:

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

Read it before doing anything else. The answer is usually visible:

- A modal you didn't dismiss
- A loading spinner that's still spinning
- An unexpected error notification
- The text you wanted, just in a different region

## 2. Classify

| Symptom | Most likely cause | Section |
|---|---|---|
| Text is on screen, but `wait_for_text` still times out | Region was stale | §A |
| Text isn't in the report either | App never drew it | §B |
| `TuiExitedError` | The app quit or crashed; read the exit code | §B |
| Passes once, fails next run | Race condition | §C |
| Input has no effect | DEC mode not enabled, or rapid burst | §D |
| Snapshot diffs without code changes | Cursor / mode flap | §E |

## §A — Stale region

The `Region` object holds a snapshot of one `Screen`. If you captured
it and *then* started a wait, the wait was checking frozen data:

```python
# BAD
region = tui.region(title="Logs")
text = region.text             # ← captured here
if "done" not in text:
    ...                        # ← stale forever
```

`wait_for_text(region=…)` is special — it re-derives the bounds from
the *current* screen on every poll. Always pass regions in that way:

```python
# GOOD
await tui.wait_for_text("done", region="Logs")
```

## §B — Text really isn't there

Quick standalone repro:

```python
import asyncio
from tuiwright import TuiSession

async def main():
    s = TuiSession()
    await s.start(["myapp"], env={"KEY": "v"}, cols=140, rows=44)
    for i in range(10):
        await asyncio.sleep(1)
        print(f"--- t={i+1}s ---")
        print(s.screen.text)
        if "<expected>" in s.screen.text:
            break
    await s.stop()

asyncio.run(main())
```

Common causes:

- Missing env var (API key, config flag) — the app silently degrades
- App crashed at startup — `s.exit_code` is no longer `None`
- Text uses Unicode that doesn't appear in `screen.text` — check
  individual cells: `s.screen.cells[row][col].char`
- App is waiting for stdin you haven't provided

## §C — Race condition

A test that passes sometimes is almost always missing a wait between
input and assertion. **Never** patch with `asyncio.sleep`; add the
right primitive:

```python
# BAD — fast on your laptop, flaky in CI
await tui.press("ctrl+p")
await asyncio.sleep(0.5)
assert "Settings" in tui.screen.text

# GOOD — deterministic everywhere
await tui.press("ctrl+p")
await tui.wait_for_text("Settings")
assert "Models" in tui.screen.text
```

If the screen continues changing after the wait (animations, layout
debouncing), follow with `wait_for_stable`:

```python
await tui.wait_for_text("Settings")
await tui.wait_for_stable(quiet_ms=150)
assert "Models" in tui.screen.text
```

## §D — Input goes nowhere

Triage in a debug script:

```python
print("mouse on:", tui.mode_enabled("mouse"))
print("paste on:", tui.mode_enabled("paste"))
print("focus on:", tui.mode_enabled("focus"))
print("DEC modes:", sorted(tui.screen.modes))
```

If the relevant mode is **off**, the app hasn't enabled it yet. Wait:

```python
await tui.wait_for_mode("mouse")
```

If the mode is on but input still has no effect, the app probably
handles one event per frame. Leave a gap between presses:

```python
await tui.press("down", times=5, delay=0.02)
```

If `shift+enter` or `ctrl+enter` acts like plain Enter, the app hasn't enabled
the [kitty keyboard protocol](../input/keys.md#the-kitty-keyboard-protocol);
a real terminal couldn't tell them apart either.

Special characters worth knowing about:

- `\x13` (Ctrl-S) and `\x11` (Ctrl-Q) are flow control in cooked mode.
  `TuiSession.start` puts the PTY in raw mode so they pass through.
  If you bypass the session and use `PtyTransport` directly, set raw
  mode yourself.
- `\x7f` (DEL, the Backspace key) is `VERASE` in cooked mode. Same
  fix.

## §E — Snapshot flaps

Cell-grid snapshots compare cursor position, mode set, and cell attrs
— not just text. Flakiness usually comes from:

1. **Cursor twitch.** The cursor moves during a redraw. Add
   `wait_for_stable(quiet_ms=200)` before the assertion.
2. **A DEC mode toggling on/off.** Make sure mode-setting completes
   before the snapshot.
3. **Variable text in the render.** Version numbers, timestamps,
   working directory, model names. Hide them with
   [`screen.mask`](../concepts/screens.md#hiding-values-that-change), or make
   the app print fixed values.

## Repeat to confirm

A test fails once → it's flaky.
A test fails 5/20 → it's reliably flaky.
A test fails 20/20 → it's broken (good news, much easier).

```bash
for i in $(seq 20); do
  pytest tests/test_x.py::test_thing -q --timeout=20 || echo "FAIL $i"
done | grep -c FAIL
```

## When you really can't reproduce

1. Bump `--tui-timeout=30` and `--timeout=60` — slow runners hide
   issues.
2. `pytest --tui-trace=on` and inspect the cast file with
   [asciinema-player](https://docs.asciinema.org/manual/player/).
3. Add `RUST_BACKTRACE=1` (or your runtime's equivalent) to `env=` so
   crashes show up clearly.
4. Open an issue with the cast file — they're plain JSON, small, and
   replay locally.
