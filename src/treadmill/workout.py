"""One CSV for each workout in the window, with a distance that the treadmill does not count.

A workout begins with the first start command and ends when the window is closed, breaks included.
`Workout` is given what the runs record, each with its time, and returns rows: no clock, no thread and no
file, so a test can feed it recordings. `WorkoutLog` puts a clock, a lock and a file around it.

The README explains the columns and events.
"""

from __future__ import annotations

import csv
import io
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from treadmill import fitshow, ftms
from treadmill.config import ESTIMATE, NO_DISTANCE, TREADMILL, WorkoutSettings
from treadmill.recording import REPORTED_WITHIN, BackgroundFile, workout_file

COLUMNS = (
    "time", "workout_s", "run", "treadmill", "event", "state", "set_speed_kmh", "elapsed_s", "running_s",
    "distance_m", "distance_kind", "distance_factor", "command", "command_speed_kmh", "result", "result_after_s",
    "stop_delay_ms", "detail",
)
CLOSE_ENOUGH = 0.1  # km/h between the speed sent and the one reported
LONGEST_GAP = 3.0  # seconds between two readings; a longer one adds nothing
YES, NO, INTERRUPTED, ACCEPTED = "yes", "no", "interrupted", "accepted"
DISCONNECT = "disconnect"  # recorded only when nobody asked for it

_RUNNING = fitshow.STATES[fitshow.RUNNING]
_STARTED = (fitshow.STATES[fitshow.COUNTDOWN], _RUNNING)
_STOPPED = tuple(fitshow.STATES[c] for c in (fitshow.STOPPING, fitshow.ENDED, fitshow.IDLE))
_RESTING = tuple(fitshow.STATES[c] for c in (fitshow.ENDED, fitshow.IDLE))
_GAP = (
    "the distance and the running time have a gap from here until the app is connected again: "
    "the belt may be moving, and nothing is counted"
)
_NOT_LOGGED = ("question", "answer")
_ECHOES = ("-> ", "<- ")  # messages that show a frame
_FORMULA = ("=", "+", "-", "@")

Row = dict[str, str]


# --- cells -------------------------------------------------------------------


def _cell(value: object) -> str:
    """Text on one line that no spreadsheet takes for a formula."""
    text = "".join(c if c.isprintable() else " " for c in str(value)).strip()
    return f"'{text}" if text.startswith(_FORMULA) else text


def _fields(fields: dict[str, object]) -> str:
    return "; ".join(f"{name}={value}" for name, value in fields.items() if value is not None)


def to_csv(rows: list[Row]) -> str:
    out = io.StringIO()
    csv.DictWriter(out, COLUMNS, lineterminator="\n").writerows(rows)
    return out.getvalue()


HEADER = "\ufeff" + ",".join(COLUMNS) + "\n"  # without the mark, Excel does not read it as UTF-8


def minutes(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02}"


def metres(distance: float | None) -> str:
    if distance is None:
        return "off"
    return f"{distance:.0f} m" if distance < 999.5 else f"{distance / 1000:.2f} km"


# --- the calculator ----------------------------------------------------------


@dataclass(eq=False)  # each command is its own, even for the same speed
class _Sent:
    """A command whose result is not known yet."""

    command: str
    at: float
    kmh: float | None = None


@dataclass(frozen=True)
class _Reading:
    at: float
    elapsed_s: int | None
    distance_m: int | None
    running: bool


class Workout:
    """Records in, rows out. `at` is always in seconds since 1970."""

    def __init__(self, settings: WorkoutSettings, simulated: bool) -> None:
        self._settings, self._simulated = settings, simulated
        self.began: float | None = None
        self.ended: float | None = None
        self.running_s = 0.0
        self._metres = 0.0  # before the factor
        self.speeds = {YES: 0, NO: 0, INTERRUPTED: 0}
        self.stop_delays: list[float] = []  # ms
        self.drops = 0
        self.gaps = 0  # drops while the belt may have been moving: the distance lacks what it did then
        self._gap_s = 0.0  # of those that are over
        self._gap_since: float | None = None
        self._run = 1
        self._pending: list[_Sent] = []
        self._rows: list[Row] = []
        self._forget_connection()

    @property
    def distance_m(self) -> float | None:
        kind = self._settings.distance
        if kind == NO_DISTANCE:
            return None
        return self._metres * self._settings.factor if kind == ESTIMATE else self._metres

    # --- what comes in; each returns the rows for it, none before the first start ---

    def begin_run(self, at: float) -> list[Row]:
        self._cut_short(at)
        self._forget_connection()
        if self.began is not None:
            self._run += 1
            self._row(at, "run-start")
        return self._taken()

    def record(
        self, at: float, kind: str, channel: str | None = None, data: bytes | None = None, **extra: object
    ) -> list[Row]:
        """What a run records, with the same arguments."""
        self._give_up_late_speeds(at)
        if kind == "command":
            self._command(at, data, extra)
        elif kind == "notification" and channel == ftms.DATA and (frame := ftms.read_treadmill_data(data)):
            self._reading(at, frame)
        elif kind == "state":
            self._state_changed(at, str(extra["state"]))
        elif kind == "end":
            if extra.get("stop_confirmed"):  # such as a Stop on a belt that was at rest: no new state came
                self._accept("stop", at, timed=False)
            self._cut_short(at)
            self._gap_over(at)
            self._row(at, "run-end", detail=_fields(extra))
        elif kind not in _NOT_LOGGED:
            self._other(at, kind, channel, data, extra)
        return self._taken()

    def message(self, at: float, text: str) -> list[Row]:
        self._give_up_late_speeds(at)
        if not text.startswith(_ECHOES):  # commands have their own rows
            self._row(at, "message", detail=text)
        return self._taken()

    def end(self, at: float) -> list[Row]:
        self._cut_short(at)
        self._gap_over(at)
        if self.began is not None:
            self.ended = at
            self._row(at, "workout-end", detail=" ".join(self.summary(at)))
        return self._taken()

    def summary(self, now: float) -> list[str]:
        """The three results and the totals, in words."""
        judged, cut = self.speeds[YES] + self.speeds[NO], self.speeds[INTERRUPTED]
        if judged:
            speeds = f"Speeds reported as set within {REPORTED_WITHIN:g} s: {self.speeds[YES]} of {judged}"
        else:
            speeds = "Speeds: none to judge"
        if cut:
            speeds += f", and {cut} cut short, which {'does' if cut == 1 else 'do'} not count"
        if self.stop_delays:
            stops = f"Stop: written {', '.join(f'{ms:g}' for ms in self.stop_delays)} ms after it was asked for"
        else:
            stops = "Stop: not sent"
        length = minutes(self._length(self.ended or now))
        kind = {ESTIMATE: " (estimate)", TREADMILL: " (treadmill)"}.get(self._settings.distance, "")
        gap = []
        if self.gaps:
            lasted = self._gap_s + (0 if self._gap_since is None else max(0.0, now - self._gap_since))
            times = "once" if self.gaps == 1 else f"{self.gaps} times"
            gap = [
                f"The distance and the running time have a gap: the connection was lost {times} while the belt may have "
                f"been moving, for {minutes(lasted)} in all, and nothing was counted then."
            ]
        return [
            f"{speeds}.",
            f"{stops}.",
            f"Length {length}, connection lost {self.drops} time{'' if self.drops == 1 else 's'}.",
            f"Running time {minutes(self.running_s)}, distance{kind} {metres(self.distance_m)}.",
            *gap,
        ]

    # --- each kind of record ---

    def _command(self, at: float, data: bytes, extra: dict[str, object]) -> None:
        name, kmh = _named(data)
        if name == "start" and self.began is None:
            self.began = at
            self._row(at, "workout-start")
            self._row(at, "run-start")
        if name == "start":
            self._rests = False  # whatever it reported before
        if self.began is None:
            return  # a Stop before any start
        if name == "stop":
            self._cut_short(at, lambda sent: sent.command != "stop")
        elif name == "speed":
            self._cut_short(at, lambda sent: sent.command == "speed" and sent.kmh != kmh)
        delay = extra.pop("since_stop_ms", None)
        if delay is not None:
            self.stop_delays.append(delay)
        self._row(at, "command", command=name, command_speed_kmh=_speed(kmh),
                  stop_delay_ms="" if delay is None else f"{delay:.1f}", detail=_fields(extra))
        self._pending.append(_Sent(name, at, kmh))

    def _reading(self, at: float, frame: ftms.TreadmillData) -> None:
        if frame.speed_kmh is not None:
            self._set_kmh = frame.speed_kmh
        reading = _Reading(at, frame.elapsed_s, frame.distance_m, self._state == _RUNNING)
        if self._last and reading.running and self.began is not None:
            self._add(self._last, reading)
        self._last = reading
        self._row(
            at, "reading", set_speed_kmh=_speed(frame.speed_kmh),
            elapsed_s="" if frame.elapsed_s is None else str(frame.elapsed_s),
        )
        if frame.speed_kmh is not None:
            for sent in [s for s in self._pending if s.command == "speed"]:
                if abs(frame.speed_kmh - sent.kmh) <= CLOSE_ENOUGH:
                    self._result(at, sent, YES, at - sent.at)

    def _add(self, before: _Reading, now: _Reading) -> None:
        """What the belt did between two readings in a row."""
        if not 0 <= now.at - before.at <= LONGEST_GAP:
            return
        if now.elapsed_s is not None and before.elapsed_s is not None:
            seconds = now.elapsed_s - before.elapsed_s  # counts running seconds only
        else:
            seconds = now.at - before.at if before.running else 0
        if not 0 <= seconds <= LONGEST_GAP:
            return
        self.running_s += seconds
        if self._settings.distance == ESTIMATE:
            self._metres += seconds * (self._set_kmh or 0) / 3.6
        elif self._settings.distance == TREADMILL and None not in (now.distance_m, before.distance_m):
            self._metres += max(0, now.distance_m - before.distance_m)

    def _state_changed(self, at: float, state: str) -> None:
        self._state = state
        self._rests = state.startswith(_RESTING)
        self._row(at, "state")
        if state.startswith(_STARTED):
            self._accept("start", at)
        elif state.startswith(_STOPPED):
            self._accept("stop", at)

    def _other(
        self, at: float, kind: str, channel: str | None, data: bytes | None, extra: dict[str, object]
    ) -> None:
        cells, remark = {}, None
        if kind == DISCONNECT:
            self._cut_short(at)
            if self.began is not None and not self._rests and self._settings.distance != NO_DISTANCE:
                remark = _GAP
                self._gap_over(at)
                self.gaps, self._gap_since = self.gaps + 1, at
            self._forget_connection()
            self.drops += self.began is not None
        elif kind == "reconnect-result" and extra["connected"]:
            self._gap_over(at)
        elif kind == "write-failed":
            name, kmh = _named(data)
            cells = {"command": name, "command_speed_kmh": _speed(kmh)}
        raw = None if data is None else data.hex(" ")
        self._row(at, kind, detail=remark or _fields({"channel": channel, "bytes": raw, **extra}), **cells)

    def _gap_over(self, at: float) -> None:
        """Connected again, or the run ended."""
        if self._gap_since is not None:
            self._gap_s += max(0.0, at - self._gap_since)
            self._gap_since = None

    # --- results ---

    def _give_up_late_speeds(self, at: float) -> None:
        for sent in [s for s in self._pending if s.command == "speed" and at - s.at > REPORTED_WITHIN]:
            self._result(at, sent, NO)

    def _accept(self, command: str, at: float, timed: bool = True) -> None:
        for sent in [s for s in self._pending if s.command == command]:
            self._result(at, sent, ACCEPTED, at - sent.at if timed else None)

    def _cut_short(self, at: float, which: Callable[[_Sent], bool] = lambda _sent: True) -> None:
        self._give_up_late_speeds(at)
        for sent in [s for s in self._pending if which(s)]:
            self._result(at, sent, INTERRUPTED)

    def _result(self, at: float, sent: _Sent, result: str, after: float | None = None) -> None:
        self._pending.remove(sent)
        if sent.command == "speed":
            self.speeds[result] += 1
        self._row(at, "result", command=sent.command, command_speed_kmh=_speed(sent.kmh), result=result,
                  result_after_s="" if after is None else f"{max(0, after):.3f}")

    # --- rows ---

    def _forget_connection(self) -> None:
        self._state = ""  # in words, as long as it is known
        self._rests = False  # the belt is known to stand still
        self._set_kmh: float | None = None
        self._last: _Reading | None = None

    def _length(self, at: float) -> float:
        return max(0.0, at - self.began) if self.began is not None else 0.0

    def _row(self, at: float, event: str, **cells: str) -> None:
        if self.began is None:
            return
        distance, kind = self.distance_m, self._settings.distance
        row = {
            **dict.fromkeys(COLUMNS, ""),
            "time": datetime.fromtimestamp(at).isoformat(sep=" ", timespec="milliseconds"),
            "workout_s": f"{self._length(at):.3f}",
            "run": str(self._run),
            "treadmill": "simulated" if self._simulated else "real",
            "event": event,
            "state": self._state,
            "running_s": f"{self.running_s:.1f}",
            "distance_m": "" if distance is None else f"{distance:.1f}",
            "distance_kind": kind,
            "distance_factor": repr(self._settings.factor).removesuffix(".0") if kind == ESTIMATE else "",
            **cells,
        }
        self._rows.append({name: _cell(value) for name, value in row.items()})

    def _taken(self) -> list[Row]:
        rows, self._rows = self._rows, []
        return rows


def _named(data: bytes | None) -> tuple[str, float | None]:
    """A command as the CSV calls it, and its speed; nothing for anything else, such as a question."""
    if data == fitshow.START:
        return "start", None
    if data == fitshow.STOP:
        return "stop", None
    steps = fitshow.target_steps(data or b"")
    return ("", None) if steps is None else ("speed", float(fitshow.MPH.kmh(steps)))


def _speed(kmh: float | None) -> str:
    return "" if kmh is None else f"{kmh:.2f}"


# --- the log -----------------------------------------------------------------


@dataclass(frozen=True)
class LogView:
    running_s: float
    distance_m: float | None  # None: off
    path: Path | None  # of the CSV, once there is one


class WorkoutLog:
    """The workout of one opening of the window, and its CSV.

    Every method may be called from any thread, never raises, and waits for no disk, except `close`.
    """

    def __init__(self, settings: WorkoutSettings, simulated: bool) -> None:
        self._simulated = simulated
        self._folder = settings.folder
        try:
            self._folder = settings.folder.absolute()  # the owner wants to find it
        except OSError:
            pass  # the current folder is gone; the file will say so
        self._lock = threading.Lock()
        self._workout = Workout(settings, simulated)
        self._file: BackgroundFile | None = None  # from the first start on
        self._closed = False

    def begin_run(self) -> None:
        self._feed(lambda at: self._workout.begin_run(at))

    def record(self, kind: str, *args: object, **fields: object) -> None:
        self._feed(lambda at: self._workout.record(at, kind, *args, **fields))

    def message(self, text: str) -> None:
        self._feed(lambda at: self._workout.message(at, text))

    def end(self) -> None:
        """The last row. Nothing is logged after it."""
        self._feed(lambda at: self._workout.end(at))
        with self._lock:
            self._closed = True

    def close(self, timeout: float) -> None:
        """Finish the file, for at most `timeout` seconds."""
        if self._file:
            self._file.close(timeout)

    def view(self) -> LogView:
        with self._lock:
            w, file = self._workout, self._file
            return LogView(w.running_s, w.distance_m, file.path if file else None)

    @property
    def file(self) -> BackgroundFile | None:
        """None while there was no start."""
        return self._file

    def summary(self) -> list[str]:
        """Nothing while there was no start."""
        with self._lock:
            return self._workout.summary(time.time()) if self._file else []

    def _feed(self, take: Callable[[float], list[Row]]) -> None:
        with self._lock:
            if self._closed:
                return
            at, text, error = time.time(), "", None
            try:
                text = to_csv(take(at))
            except Exception as e:
                error = e
            if self._workout.began is None:
                return
            if self._file is None:
                self._file = workout_file(self._folder, datetime.fromtimestamp(at), self._simulated)
                self._file.put(HEADER)
            if error:
                self._file.spoiled(error)
            elif text:
                self._file.put(text)
