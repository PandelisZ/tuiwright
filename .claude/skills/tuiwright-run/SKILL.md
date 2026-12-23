---
name: tuiwright-run
description: Run tuiwright tests with the right pytest command for the goal, such as the full suite, one test, a snapshot update, a flake hunt, or recordings for CI. Use when the user asks to "run the UI tests", "update snapshots", or "check for flakes" in a project that uses tuiwright.
---

# Running tuiwright tests

Run from the directory with `pyproject.toml`. Drop `uv run` if the project
doesn't use uv.

| Goal | Command |
|---|---|
| Everything | `uv run pytest -q` |
| One file, one test | `uv run pytest tests/test_x.py -v`, `uv run pytest tests/test_x.py::test_thing -v` |
| By keyword | `uv run pytest -k "mouse and not slow"` |
| Stop at the first failure | `uv run pytest -x --tb=short` |
| Hunt for flakes | `for i in 1 2 3 4 5; do uv run pytest -q \|\| break; done` |
| Run in parallel | `uv run pytest -n auto` (needs `pytest-xdist`) |
| Update one snapshot | `uv run pytest -k name --snapshot-update` |
| Show a full snapshot diff | `uv run pytest -vv -k name` |
| Keep recordings of every test | `uv run pytest --tui-trace=on --tui-trace-dir=traces` |
| Allow for a slow machine | `uv run pytest --tui-timeout=15` |

## Reading a failure

The report contains the command, whether the app was still running or its
exit code, the last screen, and the path of a recording (`cast:`). Read the
screen first.

- `TuiTimeoutError`: the app is running but never showed what was expected.
- `TuiExitedError`: the app quit. The exit code and last screen say why.
- `[+ received] == [- snapshot]`: the screen changed. See below.

## Updating snapshots

A snapshot update approves a UI change. Only do it if the user asked for the
change or confirms it. Update the affected tests by name, then show what
changed with `git diff -- '*.screen'`.

## Passes locally, fails in CI

- **Slow runner:** add `--tui-timeout=15`. If that fixes it, no test change is needed.
- **Missing files or variables:** the app may read config, credentials or a
  locale that exists only on your machine. Start it with `inherit_env=False`
  locally to reproduce.
- **Terminal size:** pin `cols` and `rows` in `tui.start(...)`.
- **PNG snapshots:** these need `agg` on the runner.
- Add `--tui-trace-dir=traces` and upload that folder to see what happened.

## Reporting back

Give the pass and fail counts. If a test passed only sometimes, say so and
use the `tuiwright-debug` skill. Don't re-run until it's green and call it fixed.
