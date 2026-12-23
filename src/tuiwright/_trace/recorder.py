"""Asciinema cast v2 recorder.

Writes a file that asciinema can play and ``agg`` can turn into a GIF, and
that asciinema-player can replay in a browser. Format spec:

    https://docs.asciinema.org/manual/asciicast/v2/

A cast is a JSON header followed by newline-delimited JSON event arrays
``[seconds_since_start, "o" | "i", data_string]``.

We tap into the PTY byte stream (output) and into the session's input
encoders (input echo) so the trace replay shows what the user "typed".
"""

from __future__ import annotations

import codecs
import json
import os
import time
from pathlib import Path
from typing import IO, Final

CAST_VERSION: Final[int] = 2


class CastRecorder:
    """Writes an asciinema cast v2 file.

    The recorder owns the file handle; call ``close`` to flush.
    Use ``record_output`` for bytes from the PTY (what the app
    printed) and ``record_input`` for what the test driver sent.
    """

    def __init__(
        self,
        path: Path | str,
        *,
        cols: int,
        rows: int,
        env: dict[str, str] | None = None,
        title: str | None = None,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh: IO[str] = self.path.open("w", encoding="utf-8", buffering=1)
        self._t0 = time.monotonic()
        # PTY reads split multi-byte characters at arbitrary points, so each
        # direction needs its own stateful decoder.
        utf8 = codecs.getincrementaldecoder("utf-8")
        self._decoders = {"o": utf8("replace"), "i": utf8("replace")}
        header: dict[str, object] = {
            "version": CAST_VERSION,
            "width": cols,
            "height": rows,
            "timestamp": int(time.time()),
        }
        if title:
            header["title"] = title
        if env:
            # Filter to the keys asciinema-player understands so the file
            # stays small; arbitrary keys are allowed by the spec.
            keep = {k: v for k, v in env.items() if k in ("SHELL", "TERM")}
            if keep:
                header["env"] = keep
        self._fh.write(json.dumps(header, separators=(",", ":")) + "\n")

    # -- public ---------------------------------------------------------

    def record_output(self, chunk: bytes) -> None:
        self._emit("o", chunk)

    def record_input(self, chunk: bytes) -> None:
        self._emit("i", chunk)

    def record_resize(self, cols: int, rows: int) -> None:
        """Record a terminal resize, so players re-lay-out at the right moment."""
        self._write("r", f"{cols}x{rows}")

    def mark(self, label: str) -> None:
        """Insert a marker event (asciinema v2 uses ``"m"`` for markers)."""
        self._write("m", label)

    def close(self) -> None:
        if not self._fh.closed:
            try:
                self._fh.flush()
                os.fsync(self._fh.fileno())
            except OSError:
                pass
            self._fh.close()

    # -- context manager ------------------------------------------------

    def __enter__(self) -> CastRecorder:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- internals ------------------------------------------------------

    def _emit(self, kind: str, chunk: bytes) -> None:
        # asciinema requires UTF-8 text for the data field; replace errors
        # so binary noise doesn't crash the recorder mid-test.
        text = self._decoders[kind].decode(chunk)
        if text:
            self._write(kind, text)

    def _write(self, kind: str, data: str) -> None:
        if self._fh.closed:
            return
        elapsed = round(time.monotonic() - self._t0, 6)
        self._fh.write(json.dumps([elapsed, kind, data], separators=(",", ":")) + "\n")
