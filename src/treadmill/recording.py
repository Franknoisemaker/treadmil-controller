"""The evidence of a belt test or a run: one JSON object per line, flushed as it happens.

Writing happens on a background thread, so a slow or full disk can neither
delay nor prevent Stop. For the window the file is also created there (`BackgroundRecorder`),
so that a run goes on without one.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import IO, Any, Callable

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


def _stem(prefix: str, at: datetime, simulated: bool) -> str:
    return f"{prefix}-{at:%Y-%m-%d-%H%M%S}-{'simulated' if simulated else 'real'}"


def _open_new(directory: Path, stem: str, suffix: str, mode: str, **how: Any) -> tuple[Path, IO]:
    """Create `stem` + `suffix` in `directory`, or `stem-2` and so on: nothing is ever overwritten."""
    directory.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        path = directory / (f"{stem}{suffix}" if n == 1 else f"{stem}-{n}{suffix}")
        try:
            return path, path.open(mode, **how)
        except FileExistsError:
            n += 1


def _entry(kind: str, channel: str | None, data: bytes | None, extra: dict[str, object]) -> str:
    fields: dict[str, object] = {}
    if channel is not None:
        fields["channel"] = channel
    if data is not None:
        fields["bytes"] = data.hex(" ")
    return _line(kind, {**fields, **extra})


class Recorder:
    def __init__(self, directory: Path, simulated: bool, *, prefix: str = "belt-test", **about: object) -> None:
        """Create a new file and write its first line, or raise RecordingError."""
        try:
            self.path, self._file = _open_new(
                directory, _stem(prefix, datetime.now(), simulated), ".jsonl", "x", encoding="utf-8"
            )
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
        self._writer.put(_entry(kind, channel, data, extra))

    def close(self, timeout: float = 2.0) -> str | None:
        """Finish the file. Returns what went wrong, or None when it is complete."""
        if not self._writer.close(timeout):
            return "writing it takes too long"
        try:
            self._file.close()
        except OSError as e:
            return str(self._writer.error or e)
        return str(self._writer.error) if self._writer.error else None


# --- files that hold up nothing, not even by being created ---

MISSING, INCOMPLETE, LATE = "MISSING", "INCOMPLETE", "INCOMPLETE so far"
LATE_AFTER = 2.0  # seconds that something may wait to be written


@dataclass(frozen=True)
class FileProblem:
    what: str  # MISSING, INCOMPLETE or LATE
    short: str  # why, in a few words
    why: str  # and in full


class BackgroundFile:
    """A new file, created and written on a thread of its own. Nothing here raises, and only `close` waits.

    What goes wrong is told by `problem`. Written without a buffer, so a killed app loses only what still waits.
    """

    def __init__(self, directory: Path, stem: str, suffix: str) -> None:
        self.directory = directory
        self.path: Path | None = None  # once it is created
        self._stem, self._suffix = stem, suffix
        self._file: IO[bytes] | None = None
        self._failure: FileProblem | None = None  # the first one; it stays
        self._waiting: deque[float] = deque()  # since when, for each item that is not done
        self._closing = self._overdue = False
        try:
            self._writer: BackgroundWriter | None = BackgroundWriter(lambda step: step())
        except Exception as e:  # no more threads
            self._writer = None
            self._fail(MISSING, e, f"it cannot be written in the background: {e}")
            return
        self._later(self._create)

    def put(self, text: str) -> None:
        """Have it written. Ignored after `close`."""
        if not self._closing:
            data = text.encode("utf-8", errors="replace")
            self._later(lambda: self._write(data))

    def spoiled(self, error: Exception) -> None:
        """Something that belongs into it could not even be put: it stays incomplete."""
        self._fail(INCOMPLETE, error, f"the app failed to log something: {type(error).__name__}: {error}")

    def problem(self) -> FileProblem | None:
        """What is wrong with it now. Cheap, and safe from any thread."""
        if self._failure:
            return self._failure
        try:
            oldest = self._waiting[0]
        except IndexError:
            return None
        if self._overdue or time.monotonic() - oldest > LATE_AFTER:
            return FileProblem(LATE, "the disk is too slow", f"writing in {self.directory} takes too long")
        return None

    def close(self, timeout: float) -> bool:
        """Finish it; False when that takes longer than `timeout`, and it goes on then. May be repeated."""
        if self._writer is None:
            return True
        if not self._closing:
            self._closing = True
            self._later(self._close_file)
        done = self._writer.close(timeout)
        self._overdue = not done
        return done

    def _later(self, step: Callable[[], None]) -> None:
        if self._writer is None:
            return

        def do() -> None:
            try:
                step()
            finally:
                self._waiting.popleft()

        self._waiting.append(time.monotonic())
        self._writer.put(do)

    def _fail(self, what: str, error: Exception, why: str) -> None:
        if self._failure is None:
            self._failure = FileProblem(what, getattr(error, "strerror", None) or type(error).__name__, why)

    # --- on its own thread ---

    def _create(self) -> None:
        try:
            self.path, self._file = _open_new(self.directory, self._stem, self._suffix, "xb", buffering=0)
        except Exception as e:
            self._fail(MISSING, e, f"it cannot be created in {self.directory}: {e}")

    def _write(self, data: bytes) -> None:
        # After one failure the file may end mid-line, so nothing may follow it.
        if self._file is None:
            return
        try:
            while data:
                data = data[self._file.write(data) :]
        except Exception as e:
            self._fail(INCOMPLETE, e, f"writing {self.path} failed: {e}")
            self._close_file()

    def _close_file(self) -> None:
        file, self._file = self._file, None
        if file is None:
            return
        try:
            file.close()
        except Exception as e:
            self._fail(INCOMPLETE, e, f"closing {self.path} failed: {e}")


class BackgroundRecorder:
    """The same recording as `Recorder` makes, for the window: nothing that is wrong with it ends or delays a run."""

    def __init__(self, directory: Path, simulated: bool, *, prefix: str, **about: object) -> None:
        self.file = BackgroundFile(directory, _stem(prefix, datetime.now(), simulated), ".jsonl")
        self.write("run", simulated=simulated, **about)

    def write(self, kind: str, channel: str | None = None, data: bytes | None = None, **extra: object) -> None:
        try:
            self.file.put(_entry(kind, channel, data, extra))
        except Exception as e:
            self.file.spoiled(e)


def workout_file(directory: Path, at: datetime, simulated: bool) -> BackgroundFile:
    return BackgroundFile(directory, _stem("workout", at, simulated), ".csv")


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
