---
description: "Keep an app running in the background and drive it one shell command at a time. Made for coding agents."
---

# Drive an app from the shell

`tuiwright run` starts an app in the background. Later commands act on it, and
each one prints the screen it led to. A coding agent can use this to look at an
interface step by step, without writing a script.

```console
$ tuiwright run --cols 56 --rows 14 -- tasks
[default: running, 56x14]
 0 ╭─ Tasks ──────────────────────────────── 1 of 3 done ─╮
 1 │                                                      │
 2 │  ✓ Water the plants                                  │
 3 │  ○ Renew passport                                    │
 4 │  ○ Book dentist                                      │
...
$ tuiwright press n
$ tuiwright type "Ship the release" --enter
$ tuiwright click "Ship the release"
$ tuiwright close
```

Row numbers on the left are the ones `click --at ROW COL` takes. Both count
from 0.

## Commands

| Command | |
|---|---|
| `run [--cols 100] [--rows 30] [--cwd DIR] [-e NAME=VALUE] [--clean-env] -- CMD...` | Start an app |
| `screen [--scrollback]` | Print the screen, optionally with rows that scrolled away |
| `press KEY... [--times N]` | `press ctrl+p down down enter` |
| `type TEXT [--enter]`, `paste TEXT` | |
| `click TEXT [--region TITLE] [--nth N]` or `click --at ROW COL` | `--button right`, `--double` |
| `scroll up\|down\|left\|right [--lines 3] [--at ROW COL]` | |
| `resize COLS ROWS` | |
| `wait TEXT [--region TITLE]`, `wait TEXT --gone` | Also `wait --stable` and `wait --exit` |
| `screenshot PATH` | A `.png` or `.svg` file |
| `report PATH` | Every step so far, as [HTML and Markdown](reports.md) |
| `sessions`, `close [--all]` | |

`-s NAME` picks a session, so several can run side by side. `--json` prints the
screen, size, cursor, title, exit code and recording path as JSON. Commands
exit with 1 if they fail, and say why.

Commands that send input wait for the screen to settle, for at most one second,
before they print it. If the app takes longer, follow up with `wait`.

## Turn a session into a test

Everything is recorded. `close` prints the path:

```console
$ tuiwright close
closed default; recording: /tmp/tuiwright-501/casts/default-3f9c2ab1.cast
$ tuiwright codegen --input /tmp/tuiwright-501/casts/default-3f9c2ab1.cast --output tests/test_tasks.py
```

## Good to know

- A session ends by itself after an hour without a command.
- The app inherits your environment variables, API keys included.
  `run --clean-env` passes on only `PATH`, `HOME` and locale; add more with `-e`.
- Text that starts with a dash needs `--` first: `tuiwright type -- "-v"`.
- After the app exits, its last screen stays available until you `close`.
- Sessions live in a private directory that only your user can open. The
  recording there contains everything typed and shown, including secrets.
- Don't use this for repeatable tests. Write those with
  [pytest](writing-tests.md).
