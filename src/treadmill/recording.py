"""A belt test's evidence: one JSON object per line, flushed as it happens.

Writing happens on a background thread, so a slow or full disk can neither
delay nor prevent Stop.
"""

from __future__ import annotations

import json
import queue
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

from treadmill.ftms import Monitor


class RecordingError(Exception):
    """The recording could not be created or read; the message says why."""


class BackgroundWriter:
    """Hands text to `write` on its own thread; `put` never blocks or raises."""

    def __init__(self, write: Callable[[str], None]) -> None:
        self.error: Exception | None = None  # the first one
        self._write = write
        self._queue: queue.SimpleQueue[str | None] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def put(self, text: str) -> None:
        self._queue.put(text)

    def _run(self) -> None:
        while (text := self._queue.get()) is not None:
            try:
                self._write(text)
            except Exception as e:
                self.error = self.error or e

    def close(self, timeout: float | None = None) -> bool:
        """Finish what is queued. False when that took longer than `timeout`."""
        self._queue.put(None)
        self._thread.join(timeout)
        return not self._thread.is_alive()


def _line(kind: str, fields: dict[str, object]) -> str:
    now = datetime.now().astimezone().isoformat(timespec="milliseconds")
    return json.dumps({"kind": kind, "t": now, **fields}) + "\n"


class Recorder:
    def __init__(self, directory: Path, simulated: bool, *, prefix: str = "belt-test", **about: object) -> None:
        """Create a new file and write its first line, or raise RecordingError."""
        stem = f"{prefix}-{datetime.now():%Y-%m-%d-%H%M%S}-{'simulated' if simulated else 'real'}"
        try:
            directory.mkdir(parents=True, exist_ok=True)
            n = 1
            while True:
                self.path = directory / (f"{stem}.jsonl" if n == 1 else f"{stem}-{n}.jsonl")
                try:
                    self._file = self.path.open("x", encoding="utf-8")
                    break
                except FileExistsError:
                    n += 1
            self._append(_line("run", {"simulated": simulated, **about}))
        except OSError as e:
            raise RecordingError(f"Cannot create the recording in {directory}: {e}") from e
        self._broken = False
        self._writer = BackgroundWriter(self._append_unless_broken)

    def _append(self, line: str) -> None:
        self._file.write(line)
        self._file.flush()

    def _append_unless_broken(self, line: str) -> None:
        # After one failure the file may end mid-line, so nothing may follow it.
        if self._broken:
            return
        try:
            self._append(line)
        except Exception:
            self._broken = True
            raise

    def write(self, kind: str, channel: str | None = None, data: bytes | None = None, **extra: object) -> None:
        fields: dict[str, object] = {}
        if channel is not None:
            fields["channel"] = channel
        if data is not None:
            fields["bytes"] = data.hex(" ")
        self._writer.put(_line(kind, {**fields, **extra}))

    def close(self, timeout: float = 2.0) -> str | None:
        """Finish the file. Returns what went wrong, or None when it is complete."""
        if not self._writer.close(timeout):
            return "writing it takes too long"
        try:
            self._file.close()
        except OSError as e:
            return str(self._writer.error or e)
        return str(self._writer.error) if self._writer.error else None


def load_recording(path: Path) -> list[dict]:
    """Every entry, in order. A last line cut off by a crash is left out."""
    lines = path.read_text(encoding="utf-8").splitlines()
    entries = []
    for n, line in enumerate(lines, 1):
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as e:
            if n == len(lines):
                break
            raise RecordingError(f"{path}, line {n}: {e}") from e
    return entries


def replay(entries: list[dict]) -> Monitor:
    """Feed a recording's notifications to a fresh Monitor."""
    monitor = Monitor()
    for e in entries:
        if e["kind"] == "notification":
            monitor.feed(e["channel"], bytes.fromhex(e["bytes"]))
    return monitor
