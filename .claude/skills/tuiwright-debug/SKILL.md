---
name: tuiwright-debug
description: Find out why a tuiwright test is flaky, hanging or failing. Use when a terminal UI test fails intermittently, times out, ignores input, shows an unexpected screen, or has a snapshot that keeps changing.
---

# Debugging a tuiwright test

## 1. Read the failure

```bash
uv run pytest tests/test_x.py::test_thing -v
```

The output names a report "for coding agents" (`.md`). Read that file: it has
the error, the last screen, and what changed on screen at each step. The error
also names the nearest miss, such as the right text in the wrong colour.
Usually the screen shows the cause: a dialog nobody closed, a loading message, an error,
or slightly different wording.

| What you see | Cause | Go to |
|---|---|---|
| `TuiExitedError` | The app quit or crashed | A |
| Timeout, and the text is **not** on the screen | It was never drawn, or the wording differs | B |
| Timeout, but the text **is** on the screen | It is outside the `region`, or split across lines | C |
| Fails only sometimes | A missing wait | D |
| Input has no effect | The app wasn't ready, or can't tell the key apart | E |
| `wait_for_stable` times out | Something on screen keeps changing | F |
| A snapshot changes between runs | Variable text, cursor or timing | G |

## A. The app exited

Read the exit code in the report. A negative number is a signal: `-6` is an
abort (for example a panic), `-11` a segmentation fault. The app's own error
is often on the last screen. For a Rust app, pass
`env={"RUST_BACKTRACE": "1"}`.

If it works in your shell but not in the test, compare environments. tuiwright
removes variables that describe your terminal, such as `TERM_PROGRAM`, `TMUX`
and `NO_COLOR`. Set them in `env` if the app needs them.

## B. The text isn't there

Watch what the app does over time:

```bash
uv run python - <<'PY'
import asyncio
from tuiwright import TuiSession

async def main():
    async with TuiSession() as tui:
        await tui.start(["path/to/app"], cols=100, rows=30)
        for second in range(5):
            await asyncio.sleep(1)
            print(f"--- {second + 1}s, exit code {tui.exit_code}")
            print(tui.screen.text)

asyncio.run(main())
PY
```

Then fix the expectation, give the app what it's missing (a variable, a file,
a wider terminal), or report a bug in the app. Don't just raise the timeout.

## C. The text is there

- `region="Title"` matches the first box whose top border contains that text.
  Use a longer part of the title if several match.
- Text wrapped over two lines never matches as one string. Wait for a shorter
  part, or use a regex with `\s+`.
- A stored `tui.screen` or `region.text` never updates. Pass the region to
  the wait, or read `tui.screen` again.

## D. It fails only sometimes

Find the action with no wait for its effect:

```python
await tui.press("ctrl+p")
assert "Models" in tui.screen.text                        # races the redraw

await tui.press("ctrl+p")
await tui.wait_for_text("Models", region="Settings")      # correct
```

Other common causes:

- Waiting for text that was already on screen before the action. Wait for
  something that only the action produces.
- Waiting for a title, then asserting on content drawn a moment later. Wait
  for the content.
- `wait_for_text_gone` before the text had appeared.

`asyncio.sleep` hides these on a fast machine and fails on a slow one.

## E. Input has no effect

```python
print(sorted(tui.screen.modes), tui.mode_enabled("mouse"), tui.mode_enabled("kitty_keyboard"))
```

- **Mouse, paste or focus:** `await tui.wait_for_mode("mouse")` first. If it
  never comes, the app doesn't support it.
- **`shift+enter`, `ctrl+enter`, `ctrl+shift+x`:** these only differ from the
  plain key if the app enables the kitty keyboard protocol. Use
  `await tui.wait_for_mode("kitty_keyboard")`.
- **Several quick presses:** some apps handle one event per frame. Wait for the
  effect of each, or use `press("down", times=5, delay=0.02)`.
- **Keys sent during startup:** wait for the prompt or footer first.

## F. The screen never settles

The error lists the rows that changed last. Wait for text instead, or watch
only the part you care about: `wait_for_stable(region="Files")`.

## G. The snapshot keeps changing

`uv run pytest -vv -k name` shows the full diff.

- **Ids, times, versions, paths:** hide them with
  `tui.screen.mask(r"\d+ms", regex=True)`, or make the app print fixed values.
- **The `cursor=` or `modes=` header line:** the screen was captured before
  the app finished. Wait for the last thing drawn, then
  `wait_for_stable(quiet_ms=200)`.
- **An animation:** wait for its last frame, or turn it off in the app.

## Confirm the fix

```bash
for i in $(seq 20); do uv run pytest tests/test_x.py::test_thing -q || echo "FAILED run $i"; done
```

If it still fails, keep the recording (`--tui-trace-dir=traces`). It replays
with `asciinema play` and is the best thing to attach to a bug report at
https://github.com/PandelisZ/tuiwright/issues.
