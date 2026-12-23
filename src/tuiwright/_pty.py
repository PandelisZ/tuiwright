"""Layer 1: async PTY transport built on ptyprocess.

Spawns a child process under a pseudo-terminal, exposes async reads via
``loop.add_reader``, and fans out incoming byte chunks to registered
listeners (the emulator and the cast recorder).

We deliberately stay below ``pexpect`` — it bundles regex/line semantics we
do not want for a full-screen TUI.
"""

from __future__ import annotations

import asyncio
import errno
import fcntl
import os
import signal
import struct
import termios
import tty
from collections.abc import Callable
from typing import Final, Literal

from ptyprocess import PtyProcess, PtyProcessError  # type: ignore[import-untyped]

_READ_CHUNK: Final[int] = 65536
_REAP_INTERVAL: Final[float] = 0.05  # how often we check whether the child died
_WRITE_RETRY: Final[float] = 0.002  # backoff while the child isn't reading input

ByteListener = Callable[[bytes], None]


class PtyTransport:
    """Async wrapper around a child process running under a PTY.

    Listeners registered via ``add_listener`` are invoked synchronously
    on the event loop thread each time a chunk of output bytes arrives.
    They MUST NOT block — push work to a task if needed.
    """

    def __init__(self) -> None:
        self._proc: PtyProcess | None = None
        self._fd: int = -1
        self._loop: asyncio.AbstractEventLoop | None = None
        self._listeners: list[ByteListener] = []
        self._exited: asyncio.Event = asyncio.Event()
        self._exit_status: int | None = None
        self._reap_timer: asyncio.TimerHandle | None = None
        self._outbox = bytearray()
        self._write_timer: asyncio.TimerHandle | None = None
        self._drained: asyncio.Event = asyncio.Event()
        self._drained.set()

    # -- lifecycle ------------------------------------------------------

    async def spawn(
        self,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        cols: int = 80,
        rows: int = 24,
    ) -> None:
        if self._proc is not None:
            raise RuntimeError("PtyTransport already spawned")
        self._loop = asyncio.get_running_loop()
        self._proc = PtyProcess.spawn(
            argv,
            env=env,
            cwd=cwd,
            dimensions=(rows, cols),
            echo=False,
        )
        self._fd = self._proc.fd
        # Ensure non-blocking reads — ptyprocess does not guarantee this.
        flags = fcntl.fcntl(self._fd, fcntl.F_GETFL)
        fcntl.fcntl(self._fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
        # Put the slave PTY's line discipline in raw mode. Without this,
        # bytes we write are mangled by the kernel on the way to the
        # child — e.g. DEL (0x7f) triggers VERASE and is silently dropped
        # if the child is briefly in cooked mode during startup, and
        # IXON treats Ctrl-S as XOFF. Raw mode disables ALL of that so
        # what we write is exactly what the child reads.
        _set_raw_mode(self._fd)
        self._loop.add_reader(self._fd, self._on_readable)
        self._schedule_reap(_REAP_INTERVAL)

    async def stop(self, *, timeout: float = 2.0) -> int:
        """Graceful stop: SIGTERM, wait up to ``timeout``, then SIGKILL.

        Returns the exit status, or 0 if it was our signal that ended it.
        """
        if self._proc is None:
            return self._exit_status or 0
        ours = not self._exited.is_set()
        if not self._exited.is_set():
            try:
                self._proc.kill(signal.SIGTERM)
            except (ProcessLookupError, OSError):
                pass
            try:
                await asyncio.wait_for(self._exited.wait(), timeout=timeout)
            except TimeoutError:
                try:
                    self._proc.kill(signal.SIGKILL)
                except (ProcessLookupError, OSError):
                    pass
                try:
                    await asyncio.wait_for(self._exited.wait(), timeout=1.0)
                except TimeoutError:
                    pass
        self._teardown()
        status = self._exit_status or 0
        return 0 if ours and status < 0 else status

    # -- listeners ------------------------------------------------------

    def add_listener(self, listener: ByteListener) -> None:
        self._listeners.append(listener)

    def remove_listener(self, listener: ByteListener) -> None:
        try:
            self._listeners.remove(listener)
        except ValueError:
            pass

    # -- IO -------------------------------------------------------------

    def write_bytes(self, data: bytes) -> None:
        """Queue ``data`` for the child without ever blocking the event loop.

        The kernel only buffers a few KB per PTY, so a large paste has to
        be fed in as the child reads. Await ``drain`` to wait for that.
        Input for a child that already exited is discarded.
        """
        if self._proc is None or self._fd < 0:
            raise RuntimeError("PtyTransport not running")
        if self._exited.is_set():
            return
        self._outbox += data
        self._drained.clear()
        if self._write_timer is None:
            self._flush_outbox()

    async def drain(self) -> None:
        """Wait until the child's terminal has accepted all queued input."""
        await self._drained.wait()

    def _flush_outbox(self) -> None:
        self._write_timer = None
        while self._outbox and self._fd >= 0 and not self._exited.is_set():
            try:
                written = os.write(self._fd, self._outbox)
            except BlockingIOError:
                assert self._loop is not None
                self._write_timer = self._loop.call_later(_WRITE_RETRY, self._flush_outbox)
                return
            except OSError:  # the child is gone; the reaper reports it
                break
            del self._outbox[:written]
        self._outbox.clear()
        self._drained.set()

    def kill(self, sig: signal.Signals) -> None:
        """Send the child a signal. Does nothing once it has exited."""
        if self._proc is None:
            raise RuntimeError("PtyTransport not running")
        if not self._exited.is_set():
            self._proc.kill(sig)

    def resize(self, cols: int, rows: int) -> None:
        if self._proc is None or self._fd < 0:
            raise RuntimeError("PtyTransport not running")
        winsz = struct.pack("HHHH", rows, cols, 0, 0)
        fcntl.ioctl(self._fd, termios.TIOCSWINSZ, winsz)
        # ptyprocess sends SIGWINCH automatically via setwinsize, but ioctl
        # alone is sufficient on macOS and Linux — the kernel notifies the
        # process group.

    # -- properties -----------------------------------------------------

    @property
    def alive(self) -> bool:
        return self._proc is not None and not self._exited.is_set()

    @property
    def exit_status(self) -> int | None:
        """Exit code, ``-N`` if killed by signal N, None while running."""
        return self._exit_status

    async def wait_exit(self) -> None:
        await self._exited.wait()

    # -- internals ------------------------------------------------------

    def _on_readable(self) -> None:
        if self._read_chunk() == "eof":
            # The terminal closed, but the child may still be shutting down.
            self._remove_reader()
            self._schedule_reap(0)

    def _read_chunk(self) -> Literal["data", "empty", "eof"]:
        if self._fd < 0:
            return "eof"
        try:
            chunk = os.read(self._fd, _READ_CHUNK)
        except BlockingIOError:
            return "empty"
        except OSError as exc:
            # EIO is the normal "child closed the PTY" signal on Linux/macOS.
            if exc.errno in (errno.EIO, errno.EBADF):
                return "eof"
            raise
        if not chunk:
            return "eof"
        for listener in list(self._listeners):
            listener(chunk)
        return "data"

    def _schedule_reap(self, delay: float) -> None:
        assert self._loop is not None
        if self._reap_timer is not None:
            self._reap_timer.cancel()
        self._reap_timer = self._loop.call_later(delay, self._reap)

    def _reap(self) -> None:
        """Notice the child exiting.

        EOF alone isn't enough: a daemon the child left behind can hold the
        terminal open, and a child can close its terminal before exiting.
        """
        self._reap_timer = None
        if self._proc is None or self._exited.is_set():
            return
        try:
            if self._proc.isalive():
                self._schedule_reap(_REAP_INTERVAL)
                return
            signalled = self._proc.signalstatus
            self._exit_status = -signalled if signalled else self._proc.exitstatus or 0
        except PtyProcessError:
            self._exit_status = -1  # somebody else reaped it; status unknown
        # Collect output that raced with the exit. Bounded, because a daemon
        # that inherited the terminal could keep writing forever.
        for _ in range(64):
            if self._read_chunk() != "data":
                break
        self._remove_reader()
        self._outbox.clear()
        self._drained.set()
        self._exited.set()

    def _remove_reader(self) -> None:
        if self._loop is not None and self._fd >= 0:
            try:
                self._loop.remove_reader(self._fd)
            except (ValueError, OSError):
                pass

    # -- module-level helpers ------------------------------------------

    def _teardown(self) -> None:
        self._remove_reader()
        for timer in (self._reap_timer, self._write_timer):
            if timer is not None:
                timer.cancel()
        self._drained.set()
        if self._proc is not None:
            if self._exited.is_set():
                self._proc.delayafterclose = 0  # nothing left to wait for
            try:
                self._proc.close(force=True)
            except OSError:
                pass
        self._fd = -1
        self._proc = None


def _set_raw_mode(fd: int) -> None:
    """Configure the PTY's line discipline to pass input through verbatim.

    ``tty.setraw`` does what we want for input — clears ECHO, ICANON,
    IXON, ICRNL, etc. — but is normally called on a controlling terminal.
    It works on a PTY master too because the kernel applies the line
    discipline between master and slave.

    Output processing stays on, as in any real terminal: programs that
    print plain lines (including a TUI after it restores the terminal) rely
    on the kernel turning ``\\n`` into ``\\r\\n``. Full-screen apps turn it
    off themselves.
    """
    try:
        tty.setraw(fd, termios.TCSANOW)
        attrs = termios.tcgetattr(fd)
        attrs[1] |= termios.OPOST | termios.ONLCR
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    except termios.error:
        # If the fd isn't a TTY (rare — we just opened it from ptyprocess),
        # there's nothing to configure. Silent best-effort.
        pass
