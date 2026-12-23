"""``tuiwright`` command-line entry point.

Driving an app one command at a time (see ``_live.py``):

- ``run`` starts it in the background; ``press``, ``type``, ``paste``,
  ``click``, ``scroll``, ``resize`` and ``wait`` act on it and print the
  screen; ``screen``, ``screenshot`` and ``report`` look at it; ``sessions``
  lists and ``close`` ends sessions

Recording:

- ``record`` — run a TUI interactively and record to an asciinema cast
- ``codegen`` — turn a cast into a pytest test file
- ``replay`` — replay a recorded cast against a fresh spawn (no
  assertions; useful for demos and debugging)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from tuiwright import __version__


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "_handler", None)
    if handler is None:
        parser.print_help()
        return 0
    return handler(args)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tuiwright",
        description="Playwright-style end-to-end testing for TUI applications.",
    )
    parser.add_argument("--version", action="version", version=f"tuiwright {__version__}")
    sub = parser.add_subparsers(dest="cmd", metavar="COMMAND")
    _add_live_commands(sub)

    # ----- record ----------------------------------------------------
    p_record = sub.add_parser(
        "record",
        help="Run a TUI interactively and record the session to a cast file.",
        description=(
            "Spawns CMD under a pseudo-terminal sized to your real terminal, "
            "forwards your keystrokes + mouse + resize transparently, and tees "
            "everything to an asciinema v2 cast file. Press Ctrl+] then s to "
            "snapshot, l to label, q to stop."
        ),
    )
    p_record.add_argument(
        "-c", "--cast",
        type=Path,
        default=None,
        help="Where to write the cast file (default: ./session-<timestamp>.cast).",
    )
    p_record.add_argument(
        "-o", "--output",
        type=Path,
        default=None,
        help="Also generate a pytest test file at this path on exit.",
    )
    p_record.add_argument(
        "--test-name",
        default="test_recorded",
        help="Name of the generated test function (default: test_recorded).",
    )
    p_record.add_argument(
        "--style",
        choices=["coarse", "faithful", "hybrid"],
        default="coarse",
        help="Codegen style for the generated test (default: coarse).",
    )
    p_record.add_argument(
        "--settle-ms",
        type=int,
        default=120,
        help="Milliseconds of output silence that count as 'settled' (default: 120).",
    )
    p_record.add_argument(
        "cmd",
        nargs=argparse.REMAINDER,
        help="The command (and arguments) to spawn. Prefix with -- if it starts with flags.",
    )
    p_record.set_defaults(_handler=_cmd_record)

    # ----- codegen ---------------------------------------------------
    p_codegen = sub.add_parser(
        "codegen",
        help="Generate a pytest test file from an existing cast.",
        description=(
            "Walks the cast events and emits a complete pytest async test "
            "with high-level press/type/click/wait_for_text calls."
        ),
    )
    p_codegen.add_argument(
        "-i", "--input",
        type=Path,
        required=True,
        help="Path to the asciinema v2 cast file.",
    )
    p_codegen.add_argument(
        "-o", "--output",
        type=Path,
        default=None,
        help="Write the test here. Defaults to stdout.",
    )
    p_codegen.add_argument(
        "--test-name",
        default="test_recorded",
        help="Name of the generated test function (default: test_recorded).",
    )
    p_codegen.add_argument(
        "--style",
        choices=["coarse", "faithful", "hybrid"],
        default="coarse",
        help="Codegen style for the generated test (default: coarse).",
    )
    p_codegen.add_argument(
        "--settle-ms",
        type=int,
        default=120,
        help="Milliseconds of output silence that count as 'settled' (default: 120).",
    )
    p_codegen.add_argument(
        "--cmd",
        default=None,
        help="Override the spawn command in the generated test (default: cast title).",
    )
    p_codegen.add_argument(
        "--cols",
        type=int,
        default=None,
        help="Override terminal cols in the generated test.",
    )
    p_codegen.add_argument(
        "--rows",
        type=int,
        default=None,
        help="Override terminal rows in the generated test.",
    )
    p_codegen.set_defaults(_handler=_cmd_codegen)

    # ----- replay ----------------------------------------------------
    p_replay = sub.add_parser(
        "replay",
        help="Replay a cast against a fresh spawn (no assertions).",
        description=(
            "Spawns the cast's recorded command and re-sends every input "
            "event with the original timing. Useful for demos and for "
            "verifying a recording reproduces the intended behaviour."
        ),
    )
    p_replay.add_argument(
        "cast",
        type=Path,
        help="Cast file to replay.",
    )
    p_replay.add_argument(
        "--cmd",
        default=None,
        help="Override the spawn command (default: the cast's title).",
    )
    p_replay.add_argument(
        "--speed",
        type=float,
        default=1.0,
        help="Speed multiplier for input timing (default: 1.0).",
    )
    p_replay.set_defaults(_handler=_cmd_replay)

    return parser


# ---------------------------------------------------------------------------
# record
# ---------------------------------------------------------------------------


def _cmd_record(args: argparse.Namespace) -> int:
    if not args.cmd:
        sys.stderr.write("error: provide a command to record, e.g.\n")
        sys.stderr.write("  tuiwright record python myapp.py\n")
        return 2
    cmd = list(args.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]

    cast_path = args.cast or Path.cwd() / f"session-{int(time.time())}.cast"
    cast_path = cast_path.resolve()

    from tuiwright._record.bridge import record_session

    try:
        exit_status = asyncio.run(record_session(cmd, cast_path))
    except KeyboardInterrupt:
        sys.stderr.write("\nrecording interrupted\n")
        exit_status = 130

    sys.stderr.write(f"\nrecorded {cast_path}\n")

    if args.output is not None:
        sys.stderr.write(f"generating test → {args.output}\n")
        _generate_to(args.output, cast_path, args.test_name, args.style, args.settle_ms)
        sys.stderr.write(
            "\nrun your test with:\n"
            f"  uv run pytest {args.output} -v\n"
        )
    else:
        sys.stderr.write(
            "\nnext step — generate a test:\n"
            f"  tuiwright codegen --input {cast_path} --output tests/test_recorded.py\n"
        )

    return exit_status


# ---------------------------------------------------------------------------
# live sessions
# ---------------------------------------------------------------------------


def _add_live_commands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    from tuiwright._live import DEFAULT_NAME

    def add(name: str, summary: str) -> argparse.ArgumentParser:
        parser = sub.add_parser(name, help=summary, description=summary)
        parser.add_argument("-s", "--session", default=DEFAULT_NAME, help="Session name.")
        parser.add_argument("--json", action="store_true", help="Print the result as JSON.")
        parser.set_defaults(_handler=_cmd_live)
        return parser

    def add_search(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--regex", action="store_true", help="TEXT is a regular expression.")
        parser.add_argument("--region", metavar="TITLE", help="Look only inside the box titled TITLE.")
        parser.add_argument("--timeout", type=float, help="Seconds to wait (default: 5).")

    run = add("run", "Start an app in a background session and print its screen.")
    run.add_argument("--cols", type=int, default=100)
    run.add_argument("--rows", type=int, default=30)
    run.add_argument("--cwd", default=".", help="Directory to run in.")
    run.add_argument(
        "-e", "--env", action="append", default=[], metavar="NAME=VALUE", help="Set a variable."
    )
    run.add_argument(
        "--clean-env",
        action="store_true",
        help="Pass on only PATH, HOME and locale, so the app gets none of your API keys.",
    )
    run.add_argument("argv", nargs=argparse.REMAINDER, metavar="CMD", help="The app to run.")

    screen = add("screen", "Print the screen.")
    screen.add_argument(
        "--scrollback", action="store_true", help="Include rows that scrolled off the top."
    )
    press = add("press", "Press keys, such as: press ctrl+p down down enter")
    press.add_argument("keys", nargs="+", metavar="KEY")
    press.add_argument("--times", type=int, default=1, help="Repeat the keys.")
    type_ = add("type", "Type text.")
    type_.add_argument("text")
    type_.add_argument("--enter", action="store_true", help="Press enter afterwards.")
    paste = add("paste", "Paste text as one block.")
    paste.add_argument("text")
    click = add("click", "Click text once it appears, or a position.")
    click.add_argument("text", nargs="?")
    click.add_argument("--at", nargs=2, type=int, metavar=("ROW", "COL"), help="Counted from 0.")
    click.add_argument("--nth", type=int, help="Which match, from 0, if there are several.")
    click.add_argument("--button", choices=["left", "middle", "right"], default="left")
    click.add_argument("--double", action="store_true", help="Double-click.")
    add_search(click)
    scroll = add("scroll", "Turn the mouse wheel.")
    scroll.add_argument("direction", choices=["up", "down", "left", "right"])
    scroll.add_argument("--lines", type=int, default=3)
    scroll.add_argument("--at", nargs=2, type=int, metavar=("ROW", "COL"), help="Default: middle.")
    resize = add("resize", "Change the terminal size.")
    resize.add_argument("cols", type=int)
    resize.add_argument("rows", type=int)
    wait = add("wait", "Wait for text, for the screen to settle, or for the app to exit.")
    wait.add_argument("text", nargs="?")
    wait.add_argument("--gone", action="store_true", help="Wait for TEXT to disappear.")
    wait.add_argument("--stable", action="store_true", help="Wait for the screen to stop changing.")
    wait.add_argument("--exit", action="store_true", help="Wait for the app to exit.")
    add_search(wait)
    screenshot = add("screenshot", "Save the screen as a .png or .svg image.")
    screenshot.add_argument("path")
    report = add("report", "Save every step so far as an HTML and a Markdown report.")
    report.add_argument("path")
    add("sessions", "List running sessions.")
    close = add("close", "Stop the app and end the session.")
    close.add_argument("--all", action="store_true", help="Close every session.")


def _cmd_live(args: argparse.Namespace) -> int:
    from tuiwright._live import LiveError

    try:
        return _run_live(args)
    except LiveError as error:
        if args.json:
            print(json.dumps({"error": str(error)}))
        else:
            sys.stderr.write(f"error: {error}\n")
        return 1


def _run_live(args: argparse.Namespace) -> int:
    from tuiwright import _live

    options = {
        k: v for k, v in vars(args).items() if k not in ("cmd", "_handler", "session", "json")
    }
    name, command = args.session, args.cmd
    if command == "sessions":
        found = _live.names()
        print(json.dumps(found) if args.json else "\n".join(found) or "no sessions")
        return 0
    if command == "close":
        for target in _live.names() if options["all"] else [name]:
            reply = _live.request(target, "close")
            print(json.dumps(reply) if args.json else f"closed {target}; recording: {reply['cast']}")
        return 0
    if command == "run":
        argv = options.pop("argv")
        argv = argv[1:] if argv[:1] == ["--"] else argv
        if not argv:
            raise _live.LiveError("give a command to run, such as: tuiwright run htop")
        bad = [pair for pair in options["env"] if "=" not in pair]
        if bad:
            raise _live.LiveError(f"--env takes NAME=VALUE, not {bad[0]!r}")
        options["env"] = dict(pair.split("=", 1) for pair in options["env"])
        options["cwd"] = str(Path(options["cwd"]).resolve())
        reply = _live.launch(name, argv=argv, **options)
    else:
        if "path" in options:
            options["path"] = str(Path(options["path"]).resolve())
        reply = _live.request(name, command, **options)
    if args.json:
        print(json.dumps(reply))
    elif "path" in reply:
        print(reply["path"])
    else:
        print(_format_screen(reply))
    return 0


def _format_screen(reply: dict[str, Any]) -> str:
    """The screen with row numbers, which ``click --at`` takes."""
    state = "running" if reply["exit_code"] is None else f"exited with code {reply['exit_code']}"
    cursor = "" if reply["cursor"] is None else ", cursor at row {} col {}".format(*reply["cursor"])
    lines = reply["screen"].split("\n")
    while lines and not lines[-1]:
        lines.pop()
    width = len(str(len(lines)))
    head = f"[{reply['session']}: {state}, {reply['cols']}x{reply['rows']}{cursor}]"
    return "\n".join([head, *(f"{i:>{width}} {line}".rstrip() for i, line in enumerate(lines))])


# ---------------------------------------------------------------------------
# codegen
# ---------------------------------------------------------------------------


def _cmd_codegen(args: argparse.Namespace) -> int:
    if not args.input.is_file():
        sys.stderr.write(f"error: cast file not found: {args.input}\n")
        return 2

    cmd: list[str] | str | None = args.cmd
    if isinstance(cmd, str):
        import shlex
        cmd = shlex.split(cmd)

    _generate_to(
        args.output,
        args.input,
        args.test_name,
        args.style,
        args.settle_ms,
        cmd=cmd,
        cols=args.cols,
        rows=args.rows,
    )
    return 0


def _generate_to(
    output: Path | None,
    cast: Path,
    test_name: str,
    style: str,
    settle_ms: int,
    *,
    cmd: list[str] | None = None,
    cols: int | None = None,
    rows: int | None = None,
) -> None:
    from tuiwright._record.codegen import CodegenStyle, generate_test

    rendered = generate_test(
        cast,
        command=cmd,
        test_name=test_name,
        style=CodegenStyle(style),
        settle_ms=settle_ms,
        cols=cols,
        rows=rows,
    )
    if output is None:
        sys.stdout.write(rendered)
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")


# ---------------------------------------------------------------------------
# replay
# ---------------------------------------------------------------------------


def _cmd_replay(args: argparse.Namespace) -> int:
    if not args.cast.is_file():
        sys.stderr.write(f"error: cast file not found: {args.cast}\n")
        return 2

    asyncio.run(_replay(args.cast, override_cmd=args.cmd, speed=args.speed))
    return 0


async def _replay(cast_path: Path, *, override_cmd: str | None, speed: float) -> None:
    """Re-spawn the recorded command and inject the recorded input timing."""
    import shlex

    from tuiwright._pty import PtyTransport

    header: dict = {}
    events: list[tuple[float, str, str]] = []
    with cast_path.open() as fh:
        first = fh.readline()
        if first:
            header = json.loads(first)
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if isinstance(row, list) and len(row) == 3:
                events.append((float(row[0]), str(row[1]), str(row[2])))

    argv = shlex.split(override_cmd) if override_cmd else shlex.split(str(header.get("title", "")))
    if not argv:
        sys.stderr.write("error: cast has no recorded command; pass --cmd\n")
        return

    cols = int(header.get("width", 80))
    rows = int(header.get("height", 24))
    pty = PtyTransport()

    def on_output(chunk: bytes) -> None:
        os.write(sys.stdout.fileno(), chunk)

    pty.add_listener(on_output)
    await pty.spawn(argv, cols=cols, rows=rows)

    t0 = time.monotonic()
    for ev_time, kind, data in events:
        if kind not in ("i", "r"):
            continue
        target = t0 + (ev_time / max(speed, 0.001))
        delay = target - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        if kind == "r":
            new_cols, _, new_rows = data.partition("x")
            pty.resize(int(new_cols), int(new_rows))
        else:
            pty.write_bytes(data.encode("utf-8", "replace"))

    # Give the app a moment to render the final state then stop.
    await asyncio.sleep(0.5)
    await pty.stop(timeout=2.0)


if __name__ == "__main__":
    sys.exit(main())
