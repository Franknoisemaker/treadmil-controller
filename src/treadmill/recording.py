"""The evidence of a belt test or a run: one JSON object per line, flushed as it happens.

Writing happens on a background thread, so a slow or full disk can neither
delay nor prevent Stop.
"""

from __future__ import annotations

import json
import queue
import threading
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

from treadmill import fitshow, ftms
from treadmill.ftms import Monitor


class RecordingError(Exception):
    """The recording could not be created or read; the message says why."""


class BackgroundWriter:
    """Hands whatever is put in to `write` on its own thread; `put` never blocks or raises."""

    def __init__(self, write: Callable[[Any], None]) -> None:
        self.error: Exception | None = None  # the first one
        self._write = write
        self._queue: queue.SimpleQueue[Any] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def put(self, item: object) -> None:
        self._queue.put(item)

    def _run(self) -> None:
        while (item := self._queue.get()) is not None:
            try:
                self._write(item)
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


@dataclass(frozen=True)
class SpeedChange:
    """What the treadmill made of one speed command, going by its reports until the next command."""

    kmh: float
    steps: int  # the treadmill's own
    reported_after: float | None  # seconds until it first reported that speed as set; None: not within 5 s
    kept: bool  # reported within 5 s, and in every later report too


REPORTED_WITHIN = 5.0


def speed_changes(entries: list[dict]) -> list[SpeedChange]:
    """Every speed command in a recording, in order, retries included."""
    changes = []
    commands = [i for i, e in enumerate(entries) if e["kind"] == "command"]
    for i, following in zip(commands, [*commands[1:], len(entries)]):
        steps = fitshow.target_steps(bytes.fromhex(entries[i]["bytes"]))
        if steps is None:
            continue
        sent = datetime.fromisoformat(entries[i]["t"])
        after, kept = None, False
        for e in entries[i + 1 : following]:
            if e["kind"] != "notification" or e["channel"] != ftms.DATA:
                continue
            frame = ftms.read_treadmill_data(bytes.fromhex(e["bytes"]))
            if frame is None or frame.speed_kmh is None:
                continue
            is_set = fitshow.MPH.nearest_steps(Decimal(str(frame.speed_kmh))) == steps
            if after is not None:
                kept = kept and is_set
            elif is_set:
                seconds = (datetime.fromisoformat(e["t"]) - sent).total_seconds()
                if seconds > REPORTED_WITHIN:
                    break
                after, kept = seconds, True
        changes.append(SpeedChange(float(fitshow.MPH.kmh(steps)), steps, after, kept))
    return changes
