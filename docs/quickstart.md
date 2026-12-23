---
description: "Set up a project, write a first test for a terminal app, run it, and add a snapshot."
---

# Quickstart

Five minutes to your first passing test.

## 1. Pick a TUI to test

Anything that draws to the terminal works. We'll use the `htop` binary
as an example because it's tiny and ships everywhere. Replace with
your own.

```bash
which htop || brew install htop || apt-get install htop
```

## 2. Initialise a test project

=== "uv (recommended)"

    ```bash
    mkdir tui-tests && cd tui-tests
    uv init --no-readme
    uv add --dev tuiwright pytest pytest-asyncio
    ```

=== "pip + venv"

    ```bash
    mkdir tui-tests && cd tui-tests
    python -m venv .venv
    source .venv/bin/activate
    pip install tuiwright pytest pytest-asyncio
    ```

Configure pytest for async mode in `pyproject.toml`:

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
```

## 3. Write your first test

```python title="tests/test_htop.py"
from tuiwright import TuiSession


async def test_htop_renders_header(tui: TuiSession) -> None:
    await tui.start("htop", cols=120, rows=40)
    await tui.wait_for_text("CPU", timeout=5)
    await tui.wait_for_text("Mem", timeout=5)
    assert tui.alive


async def test_htop_quits_on_q(tui: TuiSession) -> None:
    await tui.start("htop", cols=80, rows=24)
    await tui.wait_for_text("CPU")
    await tui.press("q")
    assert await tui.wait_for_exit() == 0
```

## 4. Run it

```bash
uv run pytest -v
```

You should see:

```
tests/test_htop.py::test_htop_renders_header PASSED
tests/test_htop.py::test_htop_quits_on_q     PASSED
```

## 5. Add a snapshot

A snapshot saves the whole screen, so later changes show up as a diff. Pick
a screen that looks the same every time. htop's main view shows live
numbers, but its help page doesn't change:

```python title="tests/test_htop_layout.py"
async def test_htop_help_layout(tui, screen_snapshot):
    await tui.start("htop", cols=120, rows=40)
    await tui.wait_for_text("CPU")
    await tui.press("h")
    await tui.wait_for_text("Press any key to return")
    await tui.wait_for_stable(quiet_ms=200)
    # Hide the version number, so an htop update doesn't fail the test.
    assert tui.screen.mask(r"\d+\.\d+\.\d+", regex=True) == screen_snapshot
```

First run — create the snapshot:

```bash
uv run pytest --snapshot-update
```

Then commit the generated `.screen` file under `tests/__snapshots__/`.
Subsequent runs check against it.

## What happens in a test

```mermaid
sequenceDiagram
    participant Test
    participant TuiSession
    participant PTY
    participant App as htop
    Test->>TuiSession: start("htop")
    TuiSession->>PTY: spawn under pseudo-terminal
    PTY->>App: fork + exec
    App-->>PTY: ANSI output
    PTY-->>TuiSession: bytes
    TuiSession->>TuiSession: feed pyte emulator
    Test->>TuiSession: wait_for_text("CPU")
    TuiSession-->>Test: matched
    Test->>TuiSession: press("q")
    TuiSession->>PTY: write "q"
    PTY->>App: stdin "q"
    App->>App: exit
    PTY-->>TuiSession: app exited
    Test->>TuiSession: wait_for_exit()
    TuiSession-->>Test: exit code 0
```

## Next steps

- [Set up your coding agent](guides/ai-agents.md) to write tests for you
- Build a [Hello, TUI](hello-tui.md) demo from scratch
- Understand [why we never use `sleep()`](concepts/waiting.md)
- Learn the [full key syntax](input/keys.md)
- Add [PNG regression](snapshots/png.md) to catch colour bugs
