"""The runs behind a window: a thread of their own, keys in, messages and readings out.

No Qt in here. The window calls the methods of `Panel` from its thread and never waits for
the treadmill; the run never waits for the window. So a window that is busy, hidden or
broken cannot hold up Stop, which is written from the run's thread.

For the real treadmill there is a stage before the run: scan, pick, and type the
confirmation. It is decided here, not in the window, that nothing connects without that.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from treadmill import fitshow, session
from treadmill.config import WorkoutSettings
from treadmill.control import ACTIVE, AT_REST, CANNOT_STOP, Link
from treadmill.devices import Device, scan_problem
from treadmill.recording import BackgroundFile, BackgroundRecorder, FileProblem
from treadmill.run import (
    CHECK_BEFORE_RECONNECT, CONNECTED, CONNECTING, LOST, RECONNECTING, STOP_UNCONFIRMED, Readings, Run,
)
from treadmill.session import STOP_KEY, OnKey
from treadmill.terminal import FASTER_KEY, KEYS, RECONNECT_KEY, SLOWER_KEY, START_KEY
from treadmill.workout import WorkoutLog

NO_CONNECTION = "There is no connection to the treadmill, so nothing was sent, and it is not remembered."
STOP_NOT_SENT = "NOT CONNECTED, so Stop was not sent. The app cannot stop the belt now. If it moves, pull the power plug."
LATE = 1.0  # seconds; an older Start or Faster is not carried out: nobody expects the belt to move any more
TOO_LATE = f"That press was more than {LATE:g} s ago, so it came too late and nothing was sent. Press again if you still want it."
# What the run says for a terminal, and what is true in a window instead.
_IN_A_WINDOW = {
    f"Press {RECONNECT_KEY} to reconnect": f"Press Reconnect ({RECONNECT_KEY})",
    "or Ctrl-C to leave": "or close the window to leave",
    "Ctrl-C then leaves the app": "closing the window then leaves the app",
    "it is sent if you press Space or Ctrl-C. To leave without it, pull the power plug": (
        "it is sent if you press Space. Closing the window sends it only if this run started the belt. "
        "To leave without it then, pull the power plug"
    ),
    "Ctrl-C only leaves the app": "closing the window only leaves the app",
    "the app then ends and sends nothing more": "the run then ends and sends nothing more",
}
# Where the connection stands, besides what `run` calls it.
NOT_CONNECTED, SILENT = "not connected", "silent"
# What a reconnect found, until this connection has a start of its own.
ASKING, MOVING, ABOUT_TO_MOVE, RESTING, OTHERWISE = "asking", "moving", "about to move", "resting", "otherwise"
_SILENCE = "no longer hears from the treadmill"  # in the warning of a silent treadmill
CLOSED_EARLY = "the window was closed before the app connected"
SCAN_PATIENCE = 30.0  # seconds beyond the scan's own time: macOS may be asking whether Bluetooth is allowed
NO_ANSWER = (
    "Bluetooth did not answer, so the scan was given up. If macOS asks whether this app may use Bluetooth, "
    "allow it, then scan again."
)
NOT_CHOOSING = "No treadmill is being chosen now, so nothing was done."
NOT_IN_THE_SCAN = "That device is not from the latest scan, so nothing was connected. Scan again and pick it there."
LAST_SAVING = 2.0  # seconds, once the owner left, for all files together
LONGEST_REASON = 32  # letters, for a problem with a file in the window; the messages have all of it
TRY_AGAIN = 'Not connected. "New run" tries the same treadmill again, "Another treadmill" scans for others.'


@dataclass(frozen=True)
class RealTreadmill:
    """What it takes to find, confirm and reach the real treadmill. The texts are those of `treadmill run --real`."""

    scan: Callable[[], Awaitable[list[Device]]]  # likely treadmills first
    scan_time: float  # seconds that `scan` takes, if Bluetooth answers
    link_to: Callable[[str], Link]  # by address
    is_likely: Callable[[Device], bool]
    close_other_apps: str
    conditions: str
    details: tuple[str, ...]
    confirmation: str  # what has to be typed


@dataclass(frozen=True)
class ScanView:
    """The latest scan."""

    number: int = 0
    running: bool = False
    devices: tuple[Device, ...] = ()
    problem: str = ""  # why it failed, and what to do


@dataclass(frozen=True)
class RunView:
    """One run, as far as the window shows it. Made on the run's thread."""

    readings: Readings
    connecting: bool = True
    started: bool = False  # start was sent
    stopping: bool = False  # Stop is being sent or followed
    ended: bool = False  # nothing but Stop is sent any more
    connection: str = CONNECTING  # or CONNECTED, SILENT, LOST, RECONNECTING
    found: str = ""  # by a reconnect: ASKING, MOVING, ABOUT_TO_MOVE, RESTING, OTHERWISE; empty: nothing to say


@dataclass(frozen=True)
class View:
    """Everything the window shows, apart from the messages."""

    run: RunView
    over: bool  # the run has ended and the treadmill is disconnected
    stop_confirmed: bool  # of a run that is over: by the treadmill or the owner
    can_go_again: bool
    leaving: bool
    alert: str  # the latest advice to pull the plug, and the latest such warning; empty: none
    choosing: bool = False  # a real treadmill is being picked and confirmed; there is no run
    scan: ScanView = ScanView()
    not_connected: str = ""  # of a run that is over and never connected: why, and what to check, if known
    running_s: float = 0.0  # of the whole workout, as its distance
    distance_m: float | None = 0.0  # None: the owner wants none
    csv: str = ""  # the path of the workout's CSV; empty: no workout yet
    log_problem: str = ""  # a CSV or recording that is missing or incomplete now; empty: none

    @property
    def connection(self) -> str:
        """Where it stands: NOT_CONNECTED, or what the run says. A run that was left while it was lost stays LOST."""
        if self.choosing:
            return NOT_CONNECTED
        if self.over:
            return LOST if self.run.connection in (LOST, RECONNECTING) else NOT_CONNECTED
        return self.run.connection

    @property
    def lost(self) -> bool:
        return self.connection in (LOST, RECONNECTING)

    @property
    def old(self) -> bool:
        """The readings are not current, because the connection is lost or nothing is heard."""
        return self.lost or self.run.readings.lost or self.run.readings.silent


NOTHING_YET = RunView(Readings("unknown", None, None, None, None, False))
NEW = View(NOTHING_YET, False, False, False, False, "")


def in_a_window(text: str) -> str:
    for terminal, window in _IN_A_WINDOW.items():
        text = text.replace(terminal, window)
    return text


class WindowRun(Run):
    """A run that a window drives: it can be left without anybody at a terminal."""

    closed_unstarted = False  # the owner left, and there was nothing to stop
    _dropped = False  # also while leaving, when `Run` goes on calling it connected
    _reconnected = False  # this connection is not the run's first
    _taken_over = False  # on this connection the belt was seen to run from an earlier start

    def stop(self, asked_at: float) -> None:
        if self._connection == CONNECTING:
            self._say(STOP_NOT_SENT)
        super().stop(asked_at)

    def leave_window(self, asked_at: float) -> None:
        """Close, quit or a signal: stop first if this run sent start or Stop, and else just end."""
        if self._connection in (LOST, RECONNECTING):
            self.leave()
            return
        self._terminal_closed = True  # a drop from now on ends the run: nobody will reconnect
        if self._started_or_stopping:
            self.owner_stop(asked_at)
        else:
            if not self.controller.has_ended and not self.earlier_trouble:
                self.closed_unstarted = True
            self.controller.stop_without_start = False
            self.controller.owner_stop(asked_at)

    def window_failed(self, asked_at: float, reason: str) -> None:
        """The window's own code raised. Without a connection the run goes on: nothing can be sent."""
        if self._connection in (LOST, RECONNECTING):
            return
        c = self.controller
        if self._start_asked or c.start_attempted or c.stop_begun:
            c.request_stop(asked_at, reason)
        else:  # after a reconnect too: `finish` sends Stop, unless the treadmill is known to be stopping or at rest
            c._end(reason)  # not as the owner's Stop: theirs must still work after this

    def record_error(self, text: str, traceback: str) -> None:
        self._record("window-error", error=text, traceback=traceback)

    @property
    def _started_or_stopping(self) -> bool:
        return self.controller.started_in_this_run or self.controller.stop_begun

    @property
    def stop_confirmed(self) -> bool:
        stop = self.controller.stop_result
        return bool(stop and stop.confirmed) or self.controller.standstill_confirmed

    @property
    def nothing_to_stop(self) -> bool:
        return not self._started_or_stopping and not self.earlier_trouble

    def view(self) -> RunView:
        c = self.controller
        return RunView(
            self.readings(), connecting=self._connection == CONNECTING, started=c.started_in_this_run,
            stopping=c.stop_begun, ended=c.has_ended, connection=self._where(), found=self._found(),
        )

    def _where(self) -> str:
        if self._dropped:
            return RECONNECTING if self._connection == RECONNECTING else LOST
        return SILENT if self._connection == CONNECTED and self.controller.silent else self._connection

    def _found(self) -> str:
        """What the belt does after a reconnect, as far as the treadmill has said it on this connection."""
        c = self.controller
        if not self._reconnected or self._dropped or (c.start_attempted and not self._taken_over):
            return ""
        if c.state is None:
            return ASKING
        if c.state.code in ACTIVE:  # its set speed may not be known yet
            return MOVING if c.is_running else ABOUT_TO_MOVE
        if c.state.code in AT_REST and not c.set_kmh:
            return RESTING if self._ready else ASKING  # only then does Start work
        return OTHERWISE

    def _is_connected(self, c) -> None:
        self._reconnected, self._dropped, self._taken_over = self._dropped, False, False
        super()._is_connected(c)
        self._changed()

    def _is_lost(self) -> None:
        self._dropped = True
        super()._is_lost()

    def _has_taken_over(self) -> None:
        self._taken_over = True
        super()._has_taken_over()


class _NoAnswer(Exception):
    """A scan took much longer than it should."""


class _Messages:
    """What `launch` prints to; the panel keeps the messages."""

    def __init__(self, say: session.Say) -> None:
        self.put = say

    def close(self, timeout: float | None = None) -> bool:
        return True


class Panel:
    """Runs on one treadmill, one after the other, until the owner leaves.

    Given a `RealTreadmill` instead of a link, it connects to nothing until `connect` was
    called with a device of the latest scan and the exact confirmation text.

    Everything public may be called from any thread, and returns at once, except `join`.
    """

    def __init__(
        self, treadmill: Link | RealTreadmill, *, cap: float, recordings: Path, workouts: WorkoutSettings,
        simulate: str | None = None, **timeouts: float,
    ) -> None:
        self.real = treadmill if isinstance(treadmill, RealTreadmill) else None
        self._link: Link | None = None if self.real else treadmill
        self.cap, self._recordings = cap, recordings
        self.simulated, self.simulate = self._link is not None and self._link.simulated, simulate
        self._timeouts = timeouts
        self.distance_kind = workouts.distance
        self._log = WorkoutLog(workouts, self.simulated)  # has a lock of its own, and never calls the panel
        self._recordings_made: list[BackgroundFile] = []
        self._told: set[tuple[BackgroundFile, str]] = set()  # which problems of which file
        # Guards what follows. Held only for a moment, and never while anything is waited for.
        self._lock = threading.RLock()
        self._decided = threading.Condition(self._lock)  # the owner leaves, or wants a run or a scan
        self._on_key: OnKey | None = None  # of the current run, while it takes keys
        self._loop: asyncio.AbstractEventLoop | None = None  # of the current run, while it can be reached
        self._run: WindowRun | None = None
        self._cancel_scan: Callable[[], None] | None = None  # while one is under way
        self._leaving = False
        self._run_wanted = self._scan_wanted = False  # never both
        self._outcome = ""  # of the current run, as recorded
        self._failed = False  # the window did
        self._code = 0  # the worst so far
        self._log_failed = False  # something was still missing or incomplete at the very end
        self._runs = self._scans = 0
        self._view = NEW
        with self._lock:
            self._choose() if self.real else self._ask_for_a_run()
        # The parts of the alert. Each has to go as soon as it is no longer true.
        self._plug = self._failure = self._unconfirmed = self._warning = ""
        self._messages: deque[str] = deque()
        self._farewell: deque[str] = deque()  # what was said since the owner left
        self._reported: set[tuple[int, str]] = set()  # errors of the window, by run
        # Not a daemon: whatever becomes of the window, Python waits until the belt was stopped.
        self._thread = threading.Thread(target=self._work, name="treadmill-runs", daemon=False)

    def start(self) -> None:
        """Connect and begin the first run, or for the real treadmill, the first scan."""
        self._thread.start()

    # --- the owner's actions ---

    def press(self, key: str, at: float) -> None:
        """The same as that key in the terminal; `at` is the `time.monotonic()` of the press."""
        if key in (START_KEY, FASTER_KEY) and time.monotonic() - at > LATE:
            self.say(TOO_LATE)
            return
        with self._lock:
            if self._on_key:
                self._on_key(key, at)
                return
        self.say(STOP_NOT_SENT if key == STOP_KEY else NO_CONNECTION)

    def new_run(self) -> None:
        with self._lock:
            if self._view.can_go_again and not self._leaving:
                self._ask_for_a_run()
                return
            choosing = self._view.choosing
        self.say(
            "No treadmill is chosen and confirmed yet, so there is no new run."
            if choosing else
            "A new run is only possible once the last one has ended and its stop was confirmed."
        )

    def scan_again(self) -> None:
        """Forgets what the last scan found."""
        with self._lock:
            if self._view.choosing and not self._leaving:
                if not self._view.scan.running:
                    self._choose()
                return
        self.say(NOT_CHOOSING)

    def another_treadmill(self) -> None:
        """Choose anew, beginning with a scan. What was confirmed before no longer counts."""
        with self._lock:
            if self.real and self._view.can_go_again and not self._leaving:
                self._choose()
                return
        self.say("Another treadmill can only be chosen once the last run has ended and its stop was confirmed.")

    def connect(self, device: Device, typed: str) -> bool:
        """The only way to a real treadmill. False, after saying why: nothing was connected."""
        with self._lock:
            scan = self._view.scan
            if not self.real or not self._view.choosing or self._leaving:
                problem = NOT_CHOOSING
            elif scan.running or device not in scan.devices:
                problem = NOT_IN_THE_SCAN
            elif typed != self.real.confirmation:
                problem = (
                    "Not confirmed, so nothing was connected and nothing was sent. "
                    f'Type exactly "{self.real.confirmation}", without the quotation marks.'
                )
            else:
                self._link = self.real.link_to(device.address)
                self._ask_for_a_run()
                return True
        self.say(problem)
        return False

    @property
    def choosing(self) -> bool:
        """There is no run, and none begins without `connect`."""
        with self._lock:
            return self._view.choosing

    def _ask_for_a_run(self) -> None:
        """The lock is held. At once in the view too, so that nothing else can be asked for meanwhile."""
        self._view, self._run_wanted = NEW, True
        self._decided.notify_all()

    def _choose(self) -> None:
        """Ask for a scan. The lock is held."""
        self._scans += 1
        self._view = replace(NEW, choosing=True, scan=ScanView(self._scans, running=True))
        self._scan_wanted = True
        self._decided.notify_all()

    def leave(self, at: float) -> None:
        """Stop the belt if need be, and end everything. Again, it is as Ctrl-C again in the terminal."""
        with self._lock:
            self._leaving = True
            self._view = replace(self._view, leaving=True, can_go_again=False)
            self._decided.notify_all()
            if self._cancel_scan:
                self._cancel_scan()
            self._post(lambda run: run.leave_window(at))

    def window_failed(self, error_name: str, at: float) -> None:
        """Stop the belt, because the window's own code raised."""
        with self._lock:
            self._failed = True
            self._post(lambda run: run.window_failed(at, f"an error in the window: {error_name}"))

    def report_error(self, text: str, traceback: str) -> bool:
        """Record and show an error of the window; False if this run has had the same one."""
        with self._lock:
            if (self._runs, text) in self._reported:
                return False
            self._reported.add((self._runs, text))
            self._post(lambda run: run.record_error(text, traceback))
        self.say(text, shown_only=True)
        return True

    def _post(self, action: Callable[[WindowRun], None]) -> None:
        """Have the current run, if any, do it on its own thread. The lock is held, so its loop still runs."""
        if self._loop:
            self._loop.call_soon_threadsafe(action, self._run)

    # --- what the window shows ---

    def view(self) -> View:
        problem, log = self._log_problem(), self._log.view()
        with self._lock:
            return replace(
                self._view, alert=self._alert(), running_s=log.running_s, distance_m=log.distance_m,
                csv=str(log.path or ""), log_problem=problem,
            )

    def _alert(self) -> str:
        return "\n".join(filter(None, (self._plug, self._failure, self._unconfirmed, self._warning)))

    def _log_problem(self, again: bool = False) -> str:
        """What is wrong now with the files of this opening, in short.

        In full it becomes a message: once, or with `again` also if it was told before.
        """
        parts = []
        if (csv := self._log.file) and (problem := csv.problem()):
            self._tell(csv, "The workout CSV", problem, again)
            parts.append(f"CSV {_in_short(problem)}")
        bad = [(file, problem) for file in list(self._recordings_made) if (problem := file.problem())]
        for file, problem in bad:
            self._tell(file, "The recording", problem, again)
        if bad:
            others = f" (and {len(bad) - 1} more)" if len(bad) > 1 else ""
            parts.append(f"Recording {_in_short(bad[-1][1])}{others}")
        return "\n".join(parts)

    def _tell(self, file: BackgroundFile, name: str, problem: FileProblem, again: bool) -> None:
        with self._lock:
            if (file, problem.what) in self._told and not again:
                return
            self._told.add((file, problem.what))
        self.say(f"{name} is {problem.what}: {problem.why}.")

    def messages(self, limit: int) -> list[str]:
        """The next ones, each once."""
        return _take(self._messages, limit)

    def farewell(self) -> list[str]:
        """What was said since the owner left, each once: the window may be gone before it is read."""
        return _take(self._farewell)

    @property
    def started(self) -> bool:
        return self._thread.ident is not None

    @property
    def done(self) -> bool:
        """Nothing is left running."""
        return self.started and not self._thread.is_alive()

    @property
    def exit_code(self) -> int:
        return 1 if self._failed or self._log_failed else self._code

    def join(self, timeout: float | None = None) -> bool:
        self._thread.join(timeout)
        return self.done

    def say(self, text: str, shown_only: bool = False) -> None:
        text = in_a_window(text)
        with self._lock:
            self._messages.append(text)
            if self._leaving and not shown_only:
                self._farewell.append(text)
            if text.startswith("Could not reconnect"):
                self._forget_attempt()
                self._failure = text
                if CANNOT_STOP in text:
                    self._plug = ""  # not twice
            elif text == STOP_UNCONFIRMED:
                self._unconfirmed = text
            elif "PULL THE POWER PLUG" in text:
                self._plug = text
                if CANNOT_STOP in text:
                    self._failure = self._failure.replace(f"{CANNOT_STOP} ", "")  # not twice
            elif text.startswith("WARNING") and "pull the power plug" in text.lower():
                self._warning = text
        self._log.message(text)

    def _forget_attempt(self) -> None:
        """Of the yellow texts, only the bare advice about the plug outlasts an attempt to reconnect. The lock is held."""
        if CANNOT_STOP in self._plug or CANNOT_STOP in self._failure:
            self._plug = CANNOT_STOP
        self._failure = ""

    def _forget_silence(self) -> None:
        """The lock is held."""
        if _SILENCE in self._warning:
            self._warning = ""

    def _keep_the_alert_true(self, kind: str, *args: object, **fields: object) -> None:
        """Take away what this record of the run ends. It comes before the messages about it."""
        with self._lock:
            if kind in ("heard-again", "disconnect"):
                self._forget_silence()
            elif kind == "reconnect":
                self._forget_attempt()
            elif kind == "reconnect-result" and fields["connected"]:
                self._plug = self._failure = self._warning = ""  # a Stop that was not confirmed still is not
            elif kind == "command" and fitshow.START in args:
                self._unconfirmed = ""

    # --- the runs' thread ---

    def _work(self) -> None:
        try:
            self._until_left()
        finally:
            self._finish_files()

    def _finish_files(self) -> None:
        """The workout is over. Its files get a moment; one that hangs must not keep the app."""
        self._log.end()
        until = time.monotonic() + LAST_SAVING
        self._log.close(LAST_SAVING)
        for file in self._recordings_made:
            file.close(max(0.0, until - time.monotonic()))
        self._log_failed = bool(self._log_problem(again=True))  # the farewell needs the reason too
        self._say_results("The workout")

    def _say_results(self, what: str) -> None:
        """Nothing if there was no start."""
        if results := self._log.summary():
            path = self._log.view().path
            self.say(f"{what}. " + " ".join(results))
            self.say(f"Workout CSV: {path}" if path else "There is no workout CSV.")

    def _until_left(self) -> None:
        while True:
            with self._lock:
                while not (self._leaving or self._run_wanted or self._scan_wanted):
                    self._decided.wait()
                if self._leaving:
                    return
                scanning = self._scan_wanted
                self._run_wanted = self._scan_wanted = False
                if not scanning:
                    self._run, self._outcome = None, ""
                    self._runs += 1
            if scanning:
                self._one_scan()
                continue
            try:
                code = self._one_run()
            except BaseException as e:  # the window must learn of it, and can still be closed
                code = 1
                self.say(f"The run failed: {session.describe(e)}")
            self._log_problem()  # tells it, even if nobody asks for the view
            if not self._leaving:  # else it comes in a moment, for the whole workout
                self._say_results("The workout so far")
            with self._lock:
                self._code = max(self._code, code)
                self._run_is_over()

    def _one_scan(self) -> None:
        devices: tuple[Device, ...] = ()
        problem = ""
        try:
            devices = tuple(asyncio.run(self._scan()))
        except BaseException as e:  # the window must learn of it, and can scan again
            problem = NO_ANSWER if isinstance(e, _NoAnswer) else scan_problem(e)
        with self._lock:
            scan = replace(self._view.scan, running=False, devices=devices, problem=problem)
            self._view = replace(self._view, scan=scan)

    async def _scan(self) -> list[Device]:
        loop, task = asyncio.get_running_loop(), asyncio.current_task()
        with self._lock:
            if self._leaving:
                return []
            self._cancel_scan = lambda: loop.call_soon_threadsafe(task.cancel)
        try:
            async with asyncio.timeout(self.real.scan_time + SCAN_PATIENCE) as limit:
                return await self.real.scan()
        except TimeoutError as e:
            if limit.expired():
                raise _NoAnswer from e
            raise
        finally:
            with self._lock:
                self._cancel_scan = None

    def _run_is_over(self) -> None:
        run = self._run
        confirmed = run is not None and run.stop_confirmed
        settled = confirmed or run is None or run.nothing_to_stop
        self._forget_attempt()
        self._forget_silence()
        self._unconfirmed = ""
        if settled:
            self._plug = self._warning = ""
        else:
            self._plug = self._plug or CANNOT_STOP  # the run ended after a reconnect, which took the advice away
        last = run.view() if run else NOTHING_YET
        why = self._outcome if last.connecting else ""
        if why and not (self._failed or run.controller.stopped_by_owner):
            why = f"{why}. {CHECK_BEFORE_RECONNECT}"
        if last.connecting and self.real and settled and not self._leaving:
            self.say(TRY_AGAIN)
        self._view = replace(
            self._view, run=last, over=True, stop_confirmed=confirmed, can_go_again=settled and not self._leaving,
            not_connected=why,
        )

    def _one_run(self) -> int:
        about = {"command": "window", "cap_kmh": self.cap}
        if self.simulate:
            about["simulate"] = self.simulate
        self._log.begin_run()
        return session.launch(
            self._main, simulated=self.simulated, recordings=self._recordings,
            printer=lambda: _Messages(self.say), prefix="run", background=self._new_recorder,
            intro=[
                f"Keys: {KEYS}. Closing the window stops too. Stop ends the run.",
                f"Each {FASTER_KEY} or {SLOWER_KEY} changes the speed by 0.2 km/h, from 1.6 up to the cap of "
                f"{self.cap:g} km/h.",
                f"If the connection drops: Reconnect ({RECONNECT_KEY}) tries once to connect again, closing the window leaves. "
                "Meanwhile the app cannot stop the belt.",
                "The speed shown is the one the treadmill is set to, not what the belt does.",
            ],
            about=about,
        )

    def _new_recorder(self, *args: object, **about: object) -> BackgroundRecorder:
        recorder = BackgroundRecorder(*args, **about)
        self._recordings_made.append(recorder.file)
        return recorder

    async def _main(self, record: Callable[..., None], say: session.Say) -> int:
        def note(kind: str, *args: object, **fields: object) -> None:
            if kind == "end" and run.closed_unstarted:
                fields["exit"] = 0
            if kind == "end":
                self._outcome = str(fields["outcome"])
            self._keep_the_alert_true(kind, *args, **fields)
            record(kind, *args, **fields)
            self._log.record(kind, *args, **fields)

        def show() -> None:
            view = run.view()
            with self._lock:
                self._view = replace(self._view, run=view)

        run = WindowRun(self._link, self.cap, record=note, say=say, on_change=show, **self._timeouts)
        actions = {
            START_KEY: run.start, FASTER_KEY: run.faster, SLOWER_KEY: run.slower, RECONNECT_KEY: run.reconnect,
        }

        def on_key(key: str) -> None:
            actions[key]()
            show()

        with self._lock:
            self._run = run
            left = self._leaving
            if not left:
                self._loop = asyncio.get_running_loop()
        if left:
            record("end", outcome=CLOSED_EARLY, stop="not sent", stop_confirmed=False, stop_confirmed_by=None, exit=0)
            return 0
        try:
            code = await run.conduct(self._keyboard, on_key)
        finally:
            with self._lock:
                self._loop = None
            run.on_change = lambda: None
        return 0 if run.closed_unstarted else code

    @contextmanager
    def _keyboard(self, on_key: OnKey) -> Iterator[bool]:
        with self._lock:
            self._on_key = on_key
        try:
            yield True
        finally:
            with self._lock:
                self._on_key = None


def _in_short(problem: FileProblem) -> str:
    why = problem.short
    return f"{problem.what}: {why if len(why) <= LONGEST_REASON else why[:LONGEST_REASON] + '…'}"


def _take(items: deque[str], limit: int | None = None) -> list[str]:
    taken: list[str] = []
    while items and (limit is None or len(taken) < limit):
        taken.append(items.popleft())
    return taken
