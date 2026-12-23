"""Background sessions, through the command line as an agent would use them."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

Cli = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def cli() -> Iterator[Cli]:
    # Socket paths are limited to about 100 bytes, which tmp_path can exceed.
    with TemporaryDirectory(dir="/tmp") as directory:
        def run(*args: str) -> subprocess.CompletedProcess[str]:
            env = {**os.environ, "TMPDIR": directory}
            return subprocess.run(
                [sys.executable, "-m", "tuiwright", *args],
                env=env, capture_output=True, text=True, timeout=30, check=False,
            )  # fmt: skip

        yield run
        run("close", "--all")


def test_driving_an_app(cli: Cli, demo_cmd: list[str], tmp_path: Path) -> None:
    started = cli("run", "--cols", "60", "--rows", "10", "--", *demo_cmd)
    assert started.stdout.startswith("[default: running, 60x10]\n0 Ready\n"), started.stderr
    assert "3 hello" in cli("type", "hello").stdout
    assert "Saved" in cli("press", "ctrl+s").stdout
    assert "click left R=6 C=1" in cli("click", "Events").stdout
    assert "click right R=3 C=5" in cli("click", "--at", "2", "4", "--button", "right").stdout
    assert "size=80x12" in cli("resize", "80", "12").stdout
    assert cli("wait", "Saved").returncode == 0
    assert json.loads(cli("screen", "--json").stdout)["cols"] == 80

    assert cli("screenshot", str(tmp_path / "s.png")).returncode == 0
    assert (tmp_path / "s.png").read_bytes().startswith(b"\x89PNG")
    assert cli("report", str(tmp_path / "r.html")).returncode == 0
    assert "press('ctrl+s')" in (tmp_path / "r.md").read_text()

    assert cli("sessions").stdout == "default\n"
    closed = cli("close")
    cast = Path(closed.stdout.rpartition("recording: ")[2].strip())
    assert cast.is_file()
    assert cli("sessions").stdout == "no sessions\n"
    generated = cli("codegen", "--input", str(cast))
    assert 'press("ctrl+s")' in generated.stdout


def test_named_sessions_are_separate(cli: Cli, demo_cmd: list[str]) -> None:
    for name in ("a", "b"):
        assert cli("run", "-s", name, "--", *demo_cmd).returncode == 0
    cli("type", "-s", "a", "only in a")
    assert "only in a" in cli("screen", "-s", "a").stdout
    assert "only in a" not in cli("screen", "-s", "b").stdout
    assert "already running" in cli("run", "-s", "a", "--", *demo_cmd).stderr


def test_the_screen_stays_after_the_app_exits(cli: Cli) -> None:
    cli("run", "--", sys.executable, "-c", "import sys; print('bye'); sys.exit(3)")
    ended = cli("wait", "--exit")
    assert ended.stdout == "[default: exited with code 3, 100x30, cursor at row 1 col 0]\n0 bye\n"


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["screen"], "no session named 'default'"),
        (["run"], "give a command to run"),
        (["run", "--", "/nonexistent"], "not found"),
        (["run", "-s", "../x", "--", "ls"], "a session name is"),
        (["run", "-e", "BAD", "--", "ls"], "takes NAME=VALUE"),
    ],
)
def test_mistakes(cli: Cli, args: list[str], message: str) -> None:
    result = cli(*args)
    assert result.returncode == 1
    assert message in result.stderr
    assert "Traceback" not in result.stderr
    assert cli("sessions").stdout == "no sessions\n"


def test_failures_say_why(cli: Cli, demo_cmd: list[str]) -> None:
    cli("run", "--", *demo_cmd)
    result = cli("click", "events", "--timeout", "0.1", "--json")
    assert result.returncode == 1
    assert "differs only in case" in json.loads(result.stdout)["error"]


def test_strangers_cannot_connect(cli: Cli, demo_cmd: list[str]) -> None:
    cli("run", "--", *demo_cmd)
    cast = Path(json.loads(cli("screen", "--json").stdout)["cast"])
    assert cast.parents[1].stat().st_mode & 0o077 == 0


def test_input_to_an_exited_app_fails(cli: Cli) -> None:
    cli("run", "--", sys.executable, "-c", "import sys; sys.exit(3)")
    cli("wait", "--exit")
    result = cli("press", "a")
    assert result.returncode == 1
    assert "exited with code 3" in result.stderr


def test_clean_env(cli: Cli, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_API_KEY", "hunter2")
    show = "import os; print(os.environ.get('SOME_API_KEY'), os.environ.get('EXTRA'))"
    app = ("--", sys.executable, "-c", show)
    assert "None 1" in cli("run", "--clean-env", "-e", "EXTRA=1", *app).stdout


def test_long_names_and_deep_temporary_directories(
    demo_cmd: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deep = tmp_path / ("d" * 90)
    deep.mkdir()
    monkeypatch.setenv("TMPDIR", str(deep))
    name = f"{uuid.uuid4().hex}"
    command = [sys.executable, "-m", "tuiwright"]
    try:
        run = subprocess.run(
            [*command, "run", "-s", name, "--", *demo_cmd], capture_output=True, text=True, check=False
        )
        assert "Ready" in run.stdout, run.stderr
    finally:
        closed = subprocess.run(
            [*command, "close", "-s", name], capture_output=True, text=True, check=False
        )
        Path(closed.stdout.rpartition("recording: ")[2].strip()).unlink(missing_ok=True)
