"""The safety core: the one place that writes to the treadmill, and Stop.

`Controller._write` is the only caller of `link.write`. It enforces the speed
cap on the bytes themselves and lets no command but Stop through once the run has
ended, whatever ended it. Questions still go through then: without them nobody
could tell whether Stop worked.

Commands and questions go over FitShow; speed, distance and time come over FTMS.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, TypeVar

from treadmill import fitshow, ftms
from treadmill.gatt import Service

T = TypeVar("T")

PULL_THE_PLUG = "PULL THE POWER PLUG NOW. The app cannot confirm that the belt has stopped."
ENDS_THE_APP = "Pulling the plug also ends the app, because the connection drops."
ENDS_THE_CONNECTION = "Pulling the plug also drops the connection; Ctrl-C then leaves the app."
CANNOT_STOP = "The app can no longer stop the belt. If it is moving, PULL THE POWER PLUG."
NOT_CONFIRMED = (
    "The treadmill has not confirmed the stop: it still reports stopping. "
    "If the belt moves, PULL THE POWER PLUG."
)
STANDSTILL_KEY = "y"
OFFER_STANDSTILL = (
    f"Look at the belt. If it stands still, press {STANDSTILL_KEY}: "
    "the app then ends and sends nothing more."
)
KEEPS_TRYING = "The app sends Stop again whenever the treadmill does not accept it."
MAY_RESTART = "Stop sent again now could start the belt again"
LEARN_TRIES = 3
TOO_FAST_UNITS = 30  # 0.01 real km/h, as all units here; above the speed asked for
FALLING_UNITS = 10  # 0.01 km/h; a belt that slows down by this much is not too fast yet
AT_REST = {fitshow.IDLE, fitshow.ENDED}
STOP_ACCEPTED = AT_REST | {fitshow.STOPPING}
ACTIVE = {fitshow.COUNTDOWN, fitshow.RUNNING}
# What announces a new start over FTMS, sometimes long before the FitShow state does.
_NEW_START = {
    (ftms.TRAINING_STATUS, b"\x00\x0e"): "a start countdown",
    (ftms.TRAINING_STATUS, b"\x00\x0d"): "running",
    (ftms.MACHINE_STATUS, b"\x04"): "started",
}
# What the treadmill says on 2ada without being asked, as FitShow states.
_MACHINE_STATES = {
    b"\x03": fitshow.State(fitshow.SAFETY_KEY),
    b"\x02\x01": fitshow.State(fitshow.STOPPING),
    b"\x02\x02": fitshow.State(fitshow.PAUSED),
}
# What the FTMS channels report, as FitShow states: only for naming the state.
_NAMED_STATES = {
    (ftms.TRAINING_STATUS, b"\x00\x01"): fitshow.State(fitshow.IDLE),
    (ftms.TRAINING_STATUS, b"\x00\x0d"): fitshow.State(fitshow.RUNNING),
    (ftms.TRAINING_STATUS, b"\x00\x0e"): fitshow.State(fitshow.COUNTDOWN),
    (ftms.TRAINING_STATUS, b"\x00\x0f"): fitshow.State(fitshow.STOPPING),
    (ftms.MACHINE_STATUS, b"\x04"): fitshow.State(fitshow.RUNNING),
    **{(ftms.MACHINE_STATUS, data): state for data, state in _MACHINE_STATES.items()},
}


class Link(Protocol):
    """A treadmill, real or simulated. `write` always goes to `fff2` of `fff0`."""

    simulated: bool
    services: list[Service]

    async def connect(self, on_drop: Callable[[], None]) -> None: ...

    async def subscribe(self, channel: str, on_data: Callable[[bytes], None]) -> None: ...

    async def write(self, data: bytes) -> None: ...

    async def close(self) -> None: ...


class RunEnded(Exception):
    """The run is over, so no command but Stop may be sent; the message says why."""


class CommandFailed(RunEnded):
    """A command could not be written."""


class CannotStart(Exception):
    """The treadmill's state or speed unit does not allow a start; none was sent."""


class Superseded(Exception):
    """A newer speed was asked for, so this one is not written any more."""


class _WriteFailed(Exception):
    pass


class _GaveWay(Exception):
    """Not written: a question while Stop goes first, or anything once the app is done with this connection."""


@dataclass(frozen=True)
class StopResult:
    confirmed: bool
    detail: str


@dataclass
class _Message:
    """One frame on its way to the treadmill."""

    data: bytes
    name: str | None = None  # what to call it, where the bytes alone do not say
    asked_units: int | None = None  # the speed asked for, in 0.01 km/h, before rounding to a step
    begun: bool = False  # its write has begun
    wanted: Callable[[], bool] | None = None  # of a speed that is tried: False once a newer one was asked for

    @property
    def superseded(self) -> bool:
        return self.wanted is not None and not self.wanted()


class Controller:
    """Everything about one connection. A run that reconnects gets a new one each time."""

    def __init__(
        self,
        link: Link,
        cap_kmh: float = ftms.MAX_KMH,
        *,
        record: Callable[..., None] = lambda *a, **k: None,
        say: Callable[[str], None] = lambda text: None,
        write_timeout: float = 3.0,  # a command's write
        question_timeout: float = 1.0,  # a question's write
        answer_timeout: float = 0.5,  # any frame on fff1 after a command
        state_timeout: float = 1.0,  # the state after a command
        learn_interval: float = 1.0,  # between the questions before start
        speed_timeout: float = 3.0,  # the first speed report
        try_timeout: float = 2.0,  # one try of a speed: its write, and then until it must be reported as set
        poll_interval: float = 1.0,
        fresh_for: float = 3.0,  # how long a report counts as current
        too_fast_time: float = 3.0,
        late_rest_time: float = 2.0,  # from the first set speed above 0; see `_on_state`
        stop_try_timeout: float = 1.0,  # Stop's write, and then a state that shows it was accepted
        stop_grace: float = 0.4,  # for that state, before Ctrl-C again sends Stop again
        retry_delay: float = 0.4,  # after a Stop that could not be written; it may have arrived after all
        plug_interval: float = 5.0,  # from a Stop action to the advice to pull the plug, and between those
        watch_time: float = 10.0,  # of a resting state without a break, after Stop
        unwind_timeout: float = 0.2,
        silent_after: float = 5.0,  # without any data, until the owner is warned
        let_go_after: float = 60.0,  # of accepted "stopping" with nobody at the terminal
        show_raw: bool = True,  # say every answer and notification, not only record it
        outlives_drops: bool = False,  # the run goes on after a drop, so nothing is written to the dead link
        reconnecting: bool = False,  # not the run's first connection
        started_before: bool = False,  # this run sent start on an earlier connection
    ) -> None:
        self._cap = ftms.cap_units(cap_kmh)
        self._link = link
        self._record_to = record
        self._say_to = say
        self._write_timeout = write_timeout
        self._question_timeout = question_timeout
        self._answer_timeout = answer_timeout
        self._state_timeout = state_timeout
        self._learn_interval = learn_interval
        self._speed_timeout = speed_timeout
        self._try_timeout = try_timeout
        self._poll_interval = poll_interval
        self._fresh_for = fresh_for
        self._too_fast_time = too_fast_time
        self._late_rest_time = late_rest_time
        self._stop_try_timeout = stop_try_timeout
        self._stop_grace = stop_grace
        self._retry_delay = retry_delay
        self._plug_interval = plug_interval
        self._watch_time = watch_time
        self._unwind_timeout = unwind_timeout
        self._silent_after = silent_after
        self._let_go_after = let_go_after
        self._show_raw = show_raw
        self._outlives_drops = outlives_drops
        self._reconnecting = reconnecting
        self._started_before = started_before

        self.monitor = ftms.Monitor()
        self.state: fitshow.State | None = None  # the latest FitShow state
        self.unit: fitshow.SpeedUnit | None = None
        self.start_attempted = False
        self.was_active = False  # a countdown, a running state or a set speed above 0 since start
        self.stopped_by_owner = False
        self.end_reason = ""
        self.stop_trouble = ""  # why the run failed although Stop may be confirmed in the end
        self.stop_without_start = False  # the owner's Stop is written even if this app never sent start
        self.has_standstill_key = False  # the owner can press STANDSTILL_KEY
        self.standstill_offered = False  # and was just told to, if the belt stands still
        self.standstill_confirmed = False  # by the owner: from then on nothing is written
        self.let_go = False  # nobody is there and Stop stays unconfirmed: nothing is written from then on
        self.connected = False  # all channels were subscribed; stays True after a drop
        self.silent = False  # connected, but nothing has been heard for a while
        self.on_change: Callable[[], None] = lambda: None  # called whenever something happened
        # Only with `outlives_drops`, and always at once:
        self.on_connected: Callable[[], None] = lambda: None
        self.on_lost: Callable[[], None] = lambda: None  # the connection that worked has dropped
        self.on_taken_over: Callable[[], None] = lambda: None  # a belt that this run started earlier still runs
        self.closed = False  # set once the recording's last entry is due; later data is ignored

        self._ended = asyncio.Event()
        self._finished = False
        self._dropped = False
        self._waiters: set[asyncio.Future] = set()  # see `_until`
        self._alone_since: float | None = None  # when the terminal was closed
        self._heard_at = 0.0
        self._silence_timer: asyncio.TimerHandle | None = None

        # Writing: one write at a time, except that Stop pushes the current one aside.
        self._lock = asyncio.Lock()  # held by a command until its state was asked
        self._write_lock = asyncio.Lock()
        self._sends: set[asyncio.Task] = set()  # queued and in-flight commands
        self._writing: asyncio.Task | None = None  # the link's current write
        self._stuck: asyncio.Task | None = None  # a cancelled write that would not end
        self._answers: list[bytes] | None = None  # frames since a command, while it waits for them

        # What the treadmill reported, and when.
        self._range_raw: bytes | None = None
        self._speed: int | None = None  # 0.01 km/h; what the treadmill is set to, not what the belt does
        self._speed_at = 0.0
        self._state_at = 0.0
        self._question_ids = 0
        self._asked = 0  # the latest state question that may have arrived
        self._asked_at: float | None = None  # when, until its answer comes
        self._answered = 0  # the state question that `state` came after
        self._poller: asyncio.Task | None = None
        self._ask_soon = False
        self._reported: dict[str, fitshow.State] = {}  # the latest state by channel, for naming
        self._named: fitshow.State | None = None
        self._named_by = ""  # the channel

        # The belt after start.
        self._asked_speed = ftms.MIN_UNITS  # 0.01 km/h; what "too fast" is measured against
        self._falling_from: int | None = None
        self._too_fast_timer: asyncio.TimerHandle | None = None
        self._active_reported = False  # a countdown or running on fff1, since start
        self._rest_counts = False  # even without that: `late_rest_time` is over
        self._rest_timer: asyncio.TimerHandle | None = None

        # Stop. An "action" is what asks for it: the owner, the test's end, a failure, a new start.
        self._stop_task: asyncio.Task[StopResult] | None = None
        self._stop_asked_at = 0.0
        self._stop_due = False  # an action whose Stop has not been written yet
        self._stop_writing = False
        self._stop_began_at = 0.0  # the latest one, repeats included, as in the next two
        self._asked_before_stop = 0
        self._stale_answer_due = False  # a state question from before it is still unanswered
        self._zero_since_accepted = False  # a set speed of 0 was reported
        self._rest_since: float | None = None  # when the resting states began that go on until now
        self._stopping_since: float | None = None  # the same for "stopping", since Stop was accepted
        self._watching = False  # the owner was told that Stop seems to have worked
        self._pressed_at: float | None = None  # Ctrl-C again, before Stop could be answered
        self._press_timer: asyncio.TimerHandle | None = None
        self._plug_timer: asyncio.TimerHandle | None = None
        self._offered_at = 0.0

    # --- output that can never get in the way of Stop ---

    def _say(self, text: str) -> None:
        try:
            self._say_to(text)
        except Exception:
            pass

    def _record(self, kind: str, *args: object, **extra: object) -> None:
        try:
            self._record_to(kind, *args, **extra)
        except Exception:
            pass

    # --- waiting ---

    def _notify(self, *_: object) -> None:
        for waiter in self._waiters:
            if not waiter.done():
                waiter.set_result(None)
        try:
            self.on_change()
        except Exception:
            pass

    async def wait_for(self, condition: Callable[[], object], timeout: float = math.inf) -> bool:
        """Wait until `condition` holds; False after `timeout`. Raises RunEnded once the run has ended."""
        await self._until(lambda: self._ended.is_set() or condition(), timeout)
        self.check_running()
        return bool(condition())

    def poke(self) -> None:
        """Have every waiting condition checked again."""
        self._notify()

    async def _until(self, condition: Callable[[], object], timeout: float) -> bool:
        """Wait until `condition` holds, checking whenever something happened."""
        end = time.monotonic() + timeout
        while not condition():
            left = end - time.monotonic()
            if left <= 0:
                return False
            waiter = asyncio.get_running_loop().create_future()
            self._waiters.add(waiter)
            try:
                await asyncio.wait({waiter}, timeout=left)
            finally:
                self._waiters.discard(waiter)
        return True

    # --- the connection ---

    def connection_works(self) -> None:
        """All channels are subscribed: from here on Stop can be sent, and silence counts."""
        if self._ended.is_set():
            return  # given up, or dropped again
        self.connected = True
        self._heard_at = time.monotonic()
        self._check_silence()
        if self._outlives_drops:
            # The belt may still run from an earlier connection, so from here on the owner's Stop
            # is written even without a start.
            self.stop_without_start = True
            self.on_connected()
            self._take_over()

    def _check_silence(self) -> None:
        left = self._heard_at + self._silent_after - time.monotonic()
        if left > 0:
            self._silence_timer = asyncio.get_running_loop().call_later(left, self._check_silence)
            return
        self._silence_timer, self.silent = None, True
        self._record("silent", after_s=self._silent_after)
        self._say(
            f"WARNING: the app no longer hears from the treadmill: no data for {self._silent_after:g} s. "
            "The speed and state shown are old. Stop is still sent. If the belt does not stop, "
            "pull the power plug."
        )
        self._notify()

    def _heard(self) -> None:
        self._heard_at = time.monotonic()
        if self.silent:
            self.silent = False
            self._record("heard-again")
            self._say("The app hears from the treadmill again.")
            if not self._finished:
                self._check_silence()

    def _end_silence_watch(self) -> None:
        if self._silence_timer:
            self._silence_timer.cancel()
            self._silence_timer = None

    @property
    def started_in_this_run(self) -> bool:
        return self.start_attempted or self._started_before

    def _take_over(self) -> None:
        """Once the belt is seen to run from this run's earlier start, this connection counts as started."""
        if not self._started_before or self.start_attempted or not self.connected or self._ended.is_set():
            return
        if self.state is None or self.state.code not in ACTIVE or not self._speed:
            return
        if time.monotonic() - min(self._state_at, self._speed_at) > self._fresh_for:
            return
        self.start_attempted = self.was_active = self._active_reported = True
        # Whatever it is set to now is what counts: else a faster belt would be stopped as too fast.
        self._asked_speed = max(ftms.MIN_UNITS, self._speed)
        self._record("taken-over", state=str(self.state), set_kmh=self._speed / 100)
        self.on_taken_over()

    def _may_run_from_before(self) -> bool:
        """Whether an earlier start of this run may still move the belt, as far as this connection knows."""
        if not self._started_before or not self.connected:
            return False
        # A Stop sent to a treadmill that is already stopping could start it again.
        known = self.state is not None and time.monotonic() - self._state_at <= self._fresh_for
        return not (known and self.state.code in STOP_ACCEPTED)

    # --- before start ---

    async def learn(self) -> None:
        """`look`, and raise CannotStart when what it finds does not allow a start."""
        await self.look()
        self._check_start()

    async def look(self) -> None:
        """Ask for the state and the speed range, and wait for a speed report.

        From here on the state is asked for all the time.
        """
        began = time.monotonic()
        for _ in range(LEARN_TRIES):
            before = self._answered
            await self._ask(fitshow.STATUS_QUESTION)
            if self.unit is None:
                await self._ask(fitshow.RANGE_QUESTION)
            if await self._until(
                lambda: self._answered > before and self._range_raw is not None
                and fitshow.read_range(self._range_raw) is not None,
                self._learn_interval,
            ):
                break
        self._start_polling()
        if self.state is not None:
            left = self._speed_timeout - (time.monotonic() - began)
            await self._until(lambda: self._speed is not None, left)

    def _check_start(self) -> None:
        """Raise CannotStart unless the unit is known and the belt is known to be at rest."""
        if problem := self.start_problem():
            raise CannotStart(f"{problem}. Start was not sent")

    def start_problem(self) -> str:
        """Why the treadmill cannot be started now; empty when it can."""
        now = time.monotonic()
        problem = ""
        if self.state is None:
            problem = "the treadmill did not report its state"
        elif self.state.code not in AT_REST:
            problem = f"the treadmill reports: {self.state}"
        elif now - self._state_at > self._fresh_for:
            problem = f"the treadmill no longer reports its state; the last one was: {self.state}"
        elif self._speed is None:
            problem = "the treadmill does not report the speed it is set to"
        elif self._speed:
            problem = f"the belt may already be moving: the treadmill is set to {self._speed / 100:.1f} km/h"
        elif now - self._speed_at > self._fresh_for:
            problem = "the treadmill no longer reports the speed it is set to"
        else:
            problem = self.unit_problem()
        return problem

    def unit_problem(self) -> str:
        """Why the speed unit is not known; empty when it is."""
        if self.unit is not None:
            return ""
        if self._range_raw is None:
            problem = "the treadmill did not say its speed range"
        elif fitshow.read_range(self._range_raw) is None:
            problem = f"the treadmill's speed range cannot be read ({self._range_raw.hex(' ')})"
        else:
            problem = f"the treadmill's speed range ({self._range_raw.hex(' ')}) is not the known one"
        return f"{problem}, so its speed unit is not known and the belt could run too fast"

    # --- questions ---

    def _start_polling(self) -> None:
        if self._poller is None and not self._finished:
            self._poller = asyncio.create_task(self._poll())

    async def _poll(self) -> None:
        """Ask for the state all the time, also after Stop."""
        while True:
            await self._until(lambda: self._ask_soon, self._poll_interval)
            # An answer to this question must not pass for the answer to a command.
            await self._until(lambda: self._answers is None or self._ended.is_set(), self._answer_timeout)
            self._ask_soon = False
            self._check_speed_is_reported()
            await self._ask(fitshow.STATUS_QUESTION)

    def _check_speed_is_reported(self) -> None:
        if self.start_attempted and not self._ended.is_set():
            if time.monotonic() - self._speed_at > self._fresh_for:
                self._lost(
                    "the treadmill no longer reports the speed it is set to, so a wrong one would go unnoticed"
                )

    def _ask_now(self) -> None:
        self._ask_soon = True
        self._start_polling()
        self._notify()

    async def _ask(self, question: bytes) -> None:
        """Write one question. A failure is recorded, but does not end the run."""
        try:
            await self._deliver(_Message(question), self._question_timeout)
        except (_GaveWay, _WriteFailed):
            pass
        except Exception as e:
            self._say(f"   asking failed: {type(e).__name__}: {e}")

    # --- commands ---

    async def start(self) -> None:
        await self.send(fitshow.START)

    async def set_speed(self, kmh: float) -> None:
        frame, units = self._speed_frame(kmh)
        await self.send(frame, asked_units=units)

    def _speed_frame(self, kmh: float) -> tuple[bytes, int]:
        units = ftms.speed_units(kmh)
        if self.unit is None:
            raise ValueError("the treadmill's speed unit is not known")
        return fitshow.target_speed(self.unit.nearest_steps(ftms.kmh(units))), units

    async def try_speed(
        self, kmh: float, *, wanted: Callable[[], bool], taken: Callable[[], None] = lambda: None
    ) -> str | None:
        """Write a speed once and watch whether the treadmill takes it over; a failure does not end the run.

        Returns None when it is still the reported set speed at the end of the watch,
        and otherwise what went wrong. `taken` is called when it is first reported.
        Raises Superseded as soon as `wanted` no longer holds; nothing is written
        then. Raises RunEnded when Stop or a lost connection got there first.
        """
        self.check_running()
        frame, units = self._speed_frame(kmh)
        return await self._as_command(self._try(_Message(frame, asked_units=units, wanted=wanted), taken))

    async def _try(self, message: _Message, taken: Callable[[], None]) -> str | None:
        async with self._lock:
            began, problem = time.monotonic(), ""
            try:
                await self._deliver(message, self._try_timeout)
            except _WriteFailed as e:  # it may have arrived after all, so the reports decide
                problem = f"it could not be written: {e}"
            finally:
                self._answers = None
                self._notify()
            self._ask_now()
            over = (began if problem else time.monotonic()) + self._try_timeout
            steps = fitshow.target_steps(message.data)
            is_set = lambda: self._speed_at >= began and self.set_steps == steps
            seen = is_set()
            if seen:
                taken()
            while (left := over - time.monotonic()) > 0:
                await self._until(lambda: message.superseded or (not seen and is_set()), left)
                if message.superseded:
                    raise Superseded
                if not seen and is_set():
                    seen = True
                    taken()
            if message.superseded:
                raise Superseded
            if is_set():
                self._speed_asked(self._capped(message.asked_units))  # only now may a lower speed count
                return None
            self._speed_given_up()
            if problem:
                return problem
            now = "no speed" if self._speed is None or self._speed_at < began else f"{self._speed / 100:.1f} km/h"
            return f"the treadmill {'dropped it again and ' if seen else ''}reports {now} as its set speed"

    @property
    def set_kmh(self) -> float | None:
        """The speed the treadmill says it is set to; not what the belt does."""
        return None if self._speed is None else self._speed / 100

    @property
    def set_steps(self) -> int | None:
        """The same in the treadmill's own steps."""
        if self._speed is None or self.unit is None:
            return None
        return self.unit.nearest_steps(Decimal(self._speed) / 100)

    @property
    def is_running(self) -> bool:
        return self.state is not None and self.state.code == fitshow.RUNNING

    def _capped(self, units: int) -> int:
        return min(units, self._cap)

    async def send(self, data: bytes, asked_units: int | None = None) -> None:
        """Write one command, once, then show its answer and the state after it.

        Raises CommandFailed when it cannot be written (which also ends the run),
        and RunEnded when Stop or a lost connection got there first.
        """
        data = bytes(data)
        if data == fitshow.STOP:  # never queued behind anything
            self.request_stop()
            await self._wait_for_stop()
            return
        self.check_running()
        await self._as_command(self._send(_Message(data, asked_units=asked_units)))

    async def _as_command(self, work: Coroutine[object, object, T]) -> T:
        """Do `work`, which Stop and the end of the run cancel."""
        task = asyncio.create_task(work)
        self._sends.add(task)
        task.add_done_callback(self._sends.discard)
        try:
            await asyncio.wait({task})
        finally:
            task.cancel()
        if task.cancelled():
            raise RunEnded(self.end_reason)
        return task.result()

    @property
    def has_ended(self) -> bool:
        return self._ended.is_set()

    def check_running(self) -> None:
        """Raise RunEnded once the run has ended."""
        if self._ended.is_set():
            raise RunEnded(self.end_reason)

    async def _send(self, message: _Message) -> None:
        async with self._lock:
            try:
                try:
                    await self._deliver(message, self._write_timeout)
                except _WriteFailed as e:
                    reason = f"the command '{message.name}' could not be written: {e}"
                    self._end(reason)
                    if self.start_attempted:
                        self._begin_stop(time.monotonic())
                    raise CommandFailed(reason) from e
                if not await self._until(lambda: self._answers, self._answer_timeout):
                    self._say(f"<- {message.name}: no answer")
            finally:
                self._answers = None
                self._notify()
            asked = self._asked
            self._ask_now()
            await self._until(lambda: self._answered > asked, self._state_timeout)
            self._say_state_after(message.name, asked)

    def _say_state_after(self, name: str | None, asked: int) -> None:
        self._say(f"State after '{name}': {self.state if self._answered > asked else 'not reported'}")

    # --- writing ---

    async def _deliver(self, message: _Message, timeout: float) -> None:
        """Write a command or a question, once. Raises _WriteFailed, _GaveWay or Superseded."""
        async with self._write_lock:
            self._give_way(message)
            await self._unwind(self._writing)
            self._give_way(message)
            writing = self._writing = self._begin_write(message)
            await self._until(lambda: writing.done() or message.superseded, timeout)
            if message.superseded and not writing.done():
                await self._unwind(writing)
                if message.begun:
                    self._record("write-failed", fitshow.WRITE, message.data, error="a newer speed goes first")
                raise Superseded
            await self._check_written(message, writing, timeout)

    def _give_way(self, message: _Message) -> None:
        if message.data in fitshow.QUESTIONS and (self._stop_due or self._stop_writing):
            raise _GaveWay

    def _begin_write(self, message: _Message) -> asyncio.Task:
        writing = asyncio.create_task(self._write(message))
        writing.add_done_callback(lambda t: t.cancelled() or t.exception())  # never "not retrieved"
        writing.add_done_callback(self._notify)
        return writing

    async def _check_written(self, message: _Message, writing: asyncio.Task, timeout: float) -> None:
        if not writing.done():
            await self._unwind(writing)
            problem = f"no confirmation within {timeout:g} s"
        elif writing.cancelled():
            problem = "the connection dropped" if self._dropped else "Stop goes first"
        else:
            try:
                return writing.result()
            except _WriteFailed as e:
                problem = str(e)
        self._record("write-failed", fitshow.WRITE, message.data, error=problem)
        self._say(f"   write failed ({message.data.hex(' ')}): {problem}")
        raise _WriteFailed(problem)

    async def _write(self, message: _Message) -> None:
        """The write point. Nothing here awaits between the checks and the write."""
        if self._silenced:
            raise _GaveWay
        extra: dict[str, object] = {}
        question = message.data in fitshow.QUESTIONS
        asked_before = self._asked
        if question:
            self._give_way(message)
            kind, message.name = "question", fitshow.QUESTIONS[message.data]
            if message.data == fitshow.STATUS_QUESTION:
                self._question_ids += 1
                self._asked, self._asked_at = self._question_ids, time.monotonic()
        else:
            kind = "command"
            if message.data == fitshow.STOP:
                extra = self._stop_begins()
            else:
                self._check_command(message)
                self._answers = []
        message.begun = True
        self._record(kind, fitshow.WRITE, message.data, **extra)
        if message.data != fitshow.STATUS_QUESTION:  # asked every second; only its answers are shown
            self._say(f"-> {message.name}  ({message.data.hex(' ')})")
        mine = self._asked
        try:
            await self._link.write(message.data)
        except BaseException as e:
            if message.data == fitshow.STATUS_QUESTION and self._asked == mine:
                self._asked, self._asked_at = asked_before, None  # nobody was asked
            if isinstance(e, Exception):
                raise _WriteFailed(f"{type(e).__name__}: {e}") from e
            raise

    def _check_command(self, message: _Message) -> None:
        """Refuse or lower a command other than Stop, and note what it will do."""
        steps = fitshow.target_steps(message.data)
        if steps is None and message.data != fitshow.START:
            raise ValueError(f"not an allowed command: {message.data.hex(' ') or '(empty)'}")
        self.check_running()
        if message.superseded:
            raise Superseded
        if message.data == fitshow.START:
            message.name = "start"
            if self.start_attempted:  # a second one sets a running belt back to a countdown
                raise CannotStart("start was already sent in this run. It was not sent again")
            self._check_start()
            self.start_attempted = True
            return
        # Without a start there would be no Stop at the end either.
        if not self.start_attempted or self.unit is None:
            raise ValueError("no command may be sent before start")
        unit = self.unit
        if steps < unit.lowest:
            raise ftms.LimitError(f"The speed cannot be {_kmh(unit.kmh(steps))} km/h: {ftms.SLOWEST}")
        cap = Decimal(self._cap) / 100
        if unit.kmh(steps) > cap:
            lowered = unit.steps_within(cap)
            wanted = unit.kmh(steps) if message.asked_units is None else Decimal(message.asked_units) / 100
            self._say(
                f"Speed lowered from {_kmh(wanted)} to {_kmh(unit.kmh(lowered))} km/h: "
                f"the cap is {_kmh(cap)} km/h."
            )
            steps = lowered
            message.data = fitshow.target_speed(steps)
        message.name = f"set speed {_kmh(unit.kmh(steps))} km/h, {steps / 10:g} {unit.name}"
        asked = message.asked_units if message.asked_units is not None else int(unit.kmh(steps) * 100)
        asked = self._capped(asked)
        # The treadmill may ignore a speed that is tried, so the higher of the two counts until it is taken over.
        self._speed_asked(asked if message.wanted is None else max(asked, self._asked_speed))

    async def _unwind(self, writing: asyncio.Task | None) -> None:
        """Cancel an unfinished write and give it a moment to clean up.

        bleak can still be busy with a cancelled write as it unwinds: a new write
        must not have begun by then.
        """
        if writing and not writing.done() and writing is not self._stuck:
            writing.cancel()
            await asyncio.wait({writing}, timeout=self._unwind_timeout)
            if not writing.done():
                self._stuck = writing  # do not wait for this one a second time

    # --- what the treadmill sends ---

    def on_data(self, channel: str, data: bytes) -> None:
        if self.closed or (self._dropped and self._outlives_drops):
            return
        data = bytes(data)
        self._heard()
        if channel == fitshow.NOTIFY:
            self._record("answer", channel, data)
            self._on_fitshow(data)
        else:
            self._record("notification", channel, data)
            new_start = _NEW_START.get((channel, data)) if self._accepted() else None
            if named := _NAMED_STATES.get((channel, data)):
                self._name(channel, named)
                if named.code != fitshow.STOPPING:
                    self.standstill_offered = False
            words = self.monitor.feed(channel, data) or f"not understood: {_raw(data)}"
            if channel == ftms.DATA:
                words += f"  [{self.named_state}]"
            if self._show_raw and not self._finished:
                self._say(f"   {channel}  {words}")
            if channel == ftms.DATA:
                self._on_speed(data)
            elif channel == ftms.MACHINE_STATUS and data in _MACHINE_STATES:
                self._on_state(_MACHINE_STATES[data])
            if new_start:
                self._starts_again(f"the treadmill reports: {new_start}")
        self._notify()

    @property
    def named_state(self) -> str:
        """The state in words, from whichever channel reported a change last.

        For showing and recording only: Stop goes by `state`.
        """
        return str(self._named) if self._named else self.monitor.state

    def _name(self, channel: str, state: fitshow.State) -> None:
        if self._reported.get(channel) == state:
            return  # polled again, or repeated: another channel may know better by now
        self._reported[channel] = state
        if channel != fitshow.NOTIFY and self._named:
            if state.code == self._named.code:
                return  # FitShow also knows the seconds left
            # These two answer a repeated Stop with "stopping" although the belt was at rest.
            if state.code == fitshow.STOPPING and self._named_by == fitshow.NOTIFY and self._named.code in AT_REST:
                return
        self._named, self._named_by = state, channel
        self._record("state", state=str(state))

    def _on_fitshow(self, data: bytes) -> None:
        now = time.monotonic()
        state = fitshow.read_state(data)
        if self._show_raw and not self._finished:
            self._say(f"<- {fitshow.NOTIFY}  {_raw(data)}" + (f"  (state: {state})" if state else ""))
        polled = state and self._asked_at is not None and now - self._asked_at <= self._poll_interval
        if self._answers is not None and not polled:
            self._answers.append(data)
        if state:
            self._name(fitshow.NOTIFY, state)
            if state.code != fitshow.STOPPING:
                self.standstill_offered = False
            accepted, before = self._accepted(), self._state_at
            self._asked_at = None
            self.state, self._state_at, self._answered = state, now, self._asked
            if self._stale_answer_due:  # this is most likely that answer, so it says nothing about Stop
                self._stale_answer_due = False
                self._answered = self._asked_before_stop
                self._ask_now()
            if state.code not in AT_REST or not self._accepted():
                self._rest_since = None
            elif self._rest_since is None or now - before > self._fresh_for:
                self._rest_since = now
            if state.code != fitshow.STOPPING or not self._accepted():
                self._stopping_since = None
            elif self._stopping_since is None or now - before > self._fresh_for:
                self._stopping_since = now
            if accepted and state.code in ACTIVE:
                self._starts_again(f"the treadmill reports: {state}")
            self._take_over()
            self._on_state(state)
        elif fitshow.is_range(data) and (not self.start_attempted or self.unit is None):
            speeds = fitshow.read_range(data)
            if speeds is None and self._range_raw is not None and fitshow.read_range(self._range_raw):
                return  # such as an echo of the question: the readable one stands
            self._range_raw = data
            self.unit = speeds.unit if speeds else None
            told = {"highest": speeds.highest, "lowest": speeds.lowest, "unit_byte": speeds.unit_byte} if speeds else {}
            name = self.unit.name if self.unit else "not known"
            self._record("unit", channel=fitshow.NOTIFY, data=data, unit=name, **told)
            self._say(f"The treadmill's speed unit: {name}.")

    def _on_state(self, state: fitshow.State) -> None:
        """End the run when the treadmill ended it, or somebody at the treadmill did.

        A resting state can be a late report from before start, even after the first set speed above 0.
        It counts once a countdown or running was reported, or when it still comes `late_rest_time` after that speed.
        """
        if not self.start_attempted:
            return
        if state.code in ACTIVE:
            self.was_active = self._active_reported = True
            self._clear_rest_timer()
            return
        if self._ended.is_set():
            return
        if state.code in AT_REST:
            ended = self._active_reported or self._rest_counts
        elif state.code == fitshow.STOPPING:
            ended = self.was_active  # before that, it is still about the time before start
        else:
            ended = state.code in (fitshow.PAUSED, fitshow.ERROR, fitshow.SAFETY_KEY)
        if ended:
            self._lost(f"the treadmill reports, without a command from this app: {state}")

    def _on_speed(self, data: bytes) -> None:
        frame = ftms.read_treadmill_data(data)
        if frame is None or frame.speed_kmh is None:
            return
        self._speed, self._speed_at = round(frame.speed_kmh * 100), time.monotonic()
        self._take_over()
        if self._speed:
            self.was_active = self.was_active or self.start_attempted
            self._time_late_rest()
        if self._accepted():
            # Only after a 0 since then: the reported speed can lag behind the state by a second.
            if self._speed and self._zero_since_accepted:
                self._starts_again(f"the treadmill is set to {self._speed / 100:.1f} km/h again")
            self._zero_since_accepted = not self._speed
        self._check_too_fast()

    def _time_late_rest(self) -> None:
        """At a set speed above 0: begin `late_rest_time`, once, if it is needed."""
        if not self.start_attempted or self._active_reported or self._ended.is_set():
            return
        if self._rest_timer is None and not self._rest_counts:
            self._rest_timer = asyncio.get_running_loop().call_later(self._late_rest_time, self._late_rest_over)

    def _late_rest_over(self) -> None:
        self._rest_timer = None
        self._rest_counts = True
        self._ask_now()  # only a report from now on counts, and the next regular question may be a second away

    def _clear_rest_timer(self) -> None:
        if self._rest_timer:
            self._rest_timer.cancel()
            self._rest_timer = None

    # --- too fast ---

    def _speed_asked(self, units: int) -> None:
        lower = units < self._asked_speed
        self._asked_speed, self._falling_from = units, None
        if lower or not self._over_limit():
            self._clear_too_fast()

    def _speed_given_up(self) -> None:
        """A try ended without the speed being set: only what the treadmill is set to counts again."""
        if self._speed is not None:
            units = max(ftms.MIN_UNITS, self._speed)
            if units < self._asked_speed:
                self._speed_asked(units)

    def _over_limit(self) -> bool:
        return self._speed is not None and self._speed > self._asked_speed + TOO_FAST_UNITS

    def _clear_too_fast(self) -> None:
        if self._too_fast_timer:
            self._too_fast_timer.cancel()
            self._too_fast_timer = None

    def _check_too_fast(self) -> None:
        """After each speed report. The time starts again whenever the belt has slowed down a step."""
        if not self._over_limit() or not self.start_attempted or self._ended.is_set():
            self._clear_too_fast()
            return
        if self._falling_from is None:
            self._falling_from = self._speed
        elif self._speed <= self._falling_from - FALLING_UNITS:
            self._falling_from = self._speed
            self._clear_too_fast()
        if self._too_fast_timer is None:
            self._too_fast_timer = asyncio.get_running_loop().call_later(self._too_fast_time, self._too_fast)

    def _too_fast(self) -> None:
        self._too_fast_timer = None
        if not self._ended.is_set():
            self._lost(
                f"the speed is too high: the treadmill is set to {self._speed / 100:.1f} km/h, "
                f"but {self._asked_speed / 100:.1f} km/h was asked for"
            )

    # --- ending ---

    def on_drop(self) -> None:
        if self._finished or self._dropped:
            return
        if self._outlives_drops and (self._silenced or (self.stop_result and self.stop_result.confirmed)):
            return  # the run is over, and only the app's own disconnecting is left
        self._dropped = True
        self._end_silence_watch()
        if self._reconnecting and not self.connected:
            self._end("the connection dropped during the attempt")
            return
        self._record("disconnect")
        self._say("The Bluetooth connection dropped.")
        if self._outlives_drops:
            self._after_drop()
        else:
            self._lost("the Bluetooth connection dropped")
        self._notify()

    def _after_drop(self) -> None:
        """Nothing more is written here; the owner decides what comes next."""
        stop_or_motion = self._stop_task or (self.state and self.state.code not in AT_REST)
        if self.started_in_this_run or stop_or_motion:
            self._say(CANNOT_STOP)
        self._end("the Bluetooth connection dropped")
        self._fall_silent()
        self._clear_plug_timer()
        if self.connected:
            self.on_lost()

    def _fall_silent(self) -> None:
        """End what is being written or about to be; `_silenced` keeps the rest back."""
        self.standstill_offered = False
        self._end_silence_watch()
        current = asyncio.current_task()
        for task in (self._poller, self._writing):
            if task and task is not current:
                task.cancel()
        self._notify()

    @property
    def _silenced(self) -> bool:
        """Nothing at all is written any more, not even Stop."""
        return self.standstill_confirmed or self.let_go or (self._dropped and self._outlives_drops)

    def _lost(self, reason: str) -> None:
        if self._finished:
            return
        first = self._end(reason)
        if self.start_attempted and not self._silenced:
            self._begin_stop(time.monotonic())
            if first:
                self._say(f"Sending Stop: {reason}.")

    def _end(self, reason: str) -> bool:
        """Let no command but Stop through from here on. The first reason stands."""
        if self._ended.is_set():
            return False
        self.end_reason = reason
        self._ended.set()
        self._clear_too_fast()
        self._clear_rest_timer()
        current = asyncio.current_task()
        for task in self._sends:
            if task is not current:
                task.cancel()
        self._notify()
        return True

    # --- Stop ---

    def request_stop(self, asked_at: float | None = None, reason: str = "Stop was requested") -> None:
        """Stop the belt, ahead of everything. Returns at once; safe to repeat.

        `asked_at` is the `time.monotonic()` of the action that asked for it.
        """
        if self._finished:
            return
        self._end(reason)
        self._begin_stop(time.monotonic() if asked_at is None else asked_at)

    def owner_stop(self, asked_at: float) -> None:
        """The owner's Ctrl-C (or a closing terminal). Again, it sends Stop again if that is safe."""
        if self._finished:
            return
        if not self._ended.is_set():
            self.stopped_by_owner = True
        if not self.start_attempted and not self.stop_without_start:
            self._end("you stopped it before the belt was started")
        elif self._stop_task is None:
            self.request_stop(asked_at, "you stopped it")
        else:
            self._stop_again(asked_at)

    def confirm_standstill(self, pressed_at: float) -> None:
        """The owner says that the belt stands still. Does nothing unless they were just asked."""
        if not self.standstill_offered or pressed_at < self._offered_at or not self._stays_stopping():
            return
        self.standstill_confirmed = True
        self._record("standstill-confirmed", by="owner")
        self._fall_silent()

    def terminal_closed(self, at: float) -> None:
        """Nobody can press a key any more. This alone stops nothing; see `_follow`."""
        if self._alone_since is None:
            self._alone_since = at
            self._notify()

    def _let_go(self) -> None:
        self.let_go = True
        self._record("let-go", after_s=self._let_go_after)
        self._fall_silent()

    def _stays_stopping(self) -> bool:
        return self._accepted() and self.state.code == fitshow.STOPPING

    @property
    def _stop_over(self) -> bool:
        """Whether nothing more can come of sending or following Stop."""
        return self._dropped or self._silenced

    def _stop_again(self, asked_at: float) -> None:
        """The owner asks once more: at once, but not while Stop is accepted or could still be answered."""
        if self._stop_due or self._stop_task.done():
            return
        if self._accepted():
            self._say(
                f"Stop is not sent again, because the treadmill reports: {self.state}. "
                f"{MAY_RESTART}. If the belt moves, pull the power plug."
            )
            return
        left = self._stop_began_at + self._stop_grace - time.monotonic()
        if left <= 0:
            self._stop_action(asked_at)
        elif self._press_timer is None:
            self._pressed_at = asked_at
            self._press_timer = asyncio.get_running_loop().call_later(left, self._grace_over)

    def _grace_over(self) -> None:
        asked_at = self._pressed_at
        self._forget_press()
        if not self._accepted():
            self._stop_action(asked_at)

    def _forget_press(self) -> None:
        self._pressed_at = None
        if self._press_timer:
            self._press_timer.cancel()
            self._press_timer = None

    def _begin_stop(self, asked_at: float) -> None:
        if self._stop_task is None and not self._silenced:
            self._stop_action(asked_at)
            self._stop_task = asyncio.create_task(self._stop())

    def _stop_action(self, asked_at: float) -> None:
        """Have Stop written at once; whatever was reported before does not show that it was accepted."""
        if self._stop_due or self._silenced or (self._stop_task and self._stop_task.done()):
            return
        self.standstill_offered = False
        self._stop_asked_at = asked_at
        self._stop_due = True
        self._watching = False
        # A timer that already runs is left alone: Ctrl-C again must not put the advice off.
        if self._plug_timer is None:
            self._set_plug_timer(asked_at + self._plug_interval - time.monotonic())
        self._notify()

    def _set_plug_timer(self, delay: float) -> None:
        self._plug_timer = asyncio.get_running_loop().call_later(max(0.0, delay), self._advise_the_plug)

    def _clear_plug_timer(self) -> None:
        if self._plug_timer:
            self._plug_timer.cancel()
            self._plug_timer = None

    def _advise_the_plug(self) -> None:
        self._set_plug_timer(self._plug_interval)
        self._trouble(f"Stop was not confirmed within {self._plug_interval:g} s")
        if self.has_standstill_key and self._stays_stopping():
            self.standstill_offered, self._offered_at = True, time.monotonic()
            self._say(NOT_CONFIRMED)
            self._say(OFFER_STANDSTILL)
            self._notify()
        else:
            self._say_pull_the_plug()

    def _say_pull_the_plug(self) -> None:
        self._say(PULL_THE_PLUG)
        ends = ENDS_THE_CONNECTION if self._outlives_drops else ENDS_THE_APP
        sends = f"{MAY_RESTART}, so the app does not send it." if self._accepted() else KEEPS_TRYING
        self._say(f"{sends} {ends}")

    def _trouble(self, what: str) -> None:
        self.stop_trouble = self.stop_trouble or what

    def _starts_again(self, what: str) -> None:
        """A new start after Stop was accepted: a failure, whatever a further Stop brings."""
        self._trouble(f"after Stop was accepted, {what}")
        self._stop_action(time.monotonic())
        self._say(f"Sending Stop again: {what}.")
        self._say_pull_the_plug()

    def _stop_begins(self) -> dict[str, object]:
        """Called as a Stop is written; returns what to record with it."""
        now = self._stop_began_at = time.monotonic()
        self._asked_before_stop = self._asked
        self._stale_answer_due = self._asked_at is not None and now - self._asked_at <= self._poll_interval
        self._zero_since_accepted = False
        self._rest_since = self._stopping_since = None
        if self._pressed_at is not None and not self._stop_due:  # a repeat that comes in time for Ctrl-C
            self._stop_asked_at, self._stop_due = self._pressed_at, True
        self._forget_press()
        if not self._stop_due:
            return {"repeat": True}
        self._stop_due = False
        return {"since_stop_ms": round((self._stop_began_at - self._stop_asked_at) * 1000, 1)}

    async def _stop(self) -> StopResult:
        """Send Stop until the belt is reported at rest for long enough, or the connection is gone."""
        try:
            while True:
                try:
                    if await self._stop_once():
                        return StopResult(True, f"the treadmill reports: {self.state}, for {self._watch_time:g} s")
                except _GaveWay:
                    pass  # silenced meanwhile
                except Exception as e:  # whatever it was, the belt may still be moving
                    self._say(f"Stop failed: {type(e).__name__}: {e}")
                    await asyncio.sleep(self._retry_delay)
                if self.standstill_confirmed:
                    return StopResult(
                        False, "You confirmed that the belt stands still. The treadmill itself did not confirm the stop"
                    )
                if self.let_go:
                    return StopResult(
                        False,
                        f"The terminal was closed, and the treadmill went on reporting stopping for "
                        f"{self._let_go_after:g} s. The app let go of it: the stop was not confirmed",
                    )
                if self._dropped:
                    return StopResult(False, "The connection dropped before Stop was confirmed")
        finally:
            self._watching = False
            self._forget_press()
            self._clear_plug_timer()

    async def _stop_once(self) -> bool:
        """Write Stop and see what comes of it; True when it is confirmed.

        Even a Stop whose write failed may have arrived, so the state decides.
        """
        written = await self._write_stop()
        if self._stop_over or self._stop_due:
            return False
        asked = self._asked
        self._ask_now()
        answered = lambda: self._accepted() or self._stop_due or self._stop_over
        timeout = self._stop_try_timeout if written else self._retry_delay
        early = min(timeout, self._stop_grace / 2)
        if not await self._until(answered, early):
            self._ask_now()  # the first answer may have come too early to show it
            await self._until(answered, timeout - early)
        if self._stop_over or self._stop_due:
            return False
        accepted = self._accepted()
        if written or accepted:
            self._say_state_after("stop", asked)
        return accepted and await self._follow()

    async def _write_stop(self) -> bool:
        """Write Stop once, pushing any other write aside. False when that failed."""
        message = _Message(fitshow.STOP, "stop")
        self._stop_writing = True  # before unwinding, so that no question starts meanwhile
        try:
            await self._unwind(self._writing)
            writing = self._writing = self._begin_write(message)
            await self._until(
                lambda: writing.done() or (message.begun and (self._stop_due or self._stop_over)),
                self._stop_try_timeout,
            )
            if not writing.done() and self._stop_due:
                return False  # the next one pushes this one aside
            await self._check_written(message, writing, self._stop_try_timeout)
        except _WriteFailed:
            return False
        finally:
            self._stop_writing = False
        return True

    def _accepted(self) -> bool:
        """Whether the state, asked for after the latest Stop and still current, shows that Stop arrived.

        Meanwhile no Stop is written: this treadmill may take a repeated one for a start.
        """
        return (
            self._stop_task is not None
            and not self._finished
            and not self._stop_due
            and self.state is not None
            and self.state.code in STOP_ACCEPTED
            and self._answered > self._asked_before_stop
            and time.monotonic() - self._state_at <= self._fresh_for
        )

    async def _follow(self) -> bool:
        """Wait while Stop is accepted; True once the treadmill was at rest for the whole watch."""
        self._say(
            f"Stop was accepted: the treadmill reports: {self.state}. "
            "The app does not send it again meanwhile, because that could start the belt again."
        )
        while self._accepted() and not self._stop_over:
            since, stopping, alone = self._rest_since, self._stopping_since, self._alone_since
            if self._watching != (since is not None):
                self._rest_changed(since is not None)
            now = time.monotonic()
            due = self._state_at + self._fresh_for + 0.001
            over = None if since is None else since + self._watch_time
            if over is not None:
                if self._state_at >= over:
                    return True
                if now < over:
                    due = min(due, over)
                else:
                    self._ask_now()  # only a report from after the watch shows that the rest lasted
            if stopping is not None and alone is not None:
                last = max(stopping, alone) + self._let_go_after
                if now >= last:
                    self._let_go()
                    break
                due = min(due, last)
            await self._until(
                lambda: self._stop_over or not self._accepted() or self._rest_since != since
                or self._stopping_since != stopping or self._alone_since != alone
                or (over is not None and self._state_at >= over),
                due - now,
            )
        self.standstill_offered = False
        self._watching = False
        if not self._stop_due and not self._stop_over:
            what = "stopped reporting its state" if self.state.code in STOP_ACCEPTED else f"reported: {self.state}"
            self._trouble(f"after Stop was accepted, the treadmill {what}")
            self._say(f"Not confirmed: the treadmill {what}. Sending Stop again.")
            self._say_pull_the_plug()
            if self._plug_timer is None:
                self._set_plug_timer(self._plug_interval)
        return False

    def _rest_changed(self, at_rest: bool) -> None:
        self._watching = at_rest
        if at_rest:
            self._clear_plug_timer()
            self._say(
                f"Stop seems to have worked. Waiting {self._watch_time:g} s to be sure. "
                "Watch the belt; if it moves, pull the power plug."
            )
        else:
            self._say(f"Not confirmed yet: the treadmill reports: {self.state}.")
            if self._plug_timer is None:
                self._set_plug_timer(self._plug_interval)

    async def _wait_for_stop(self) -> None:
        """Wait out the Stop sequence; being cancelled does not cut it short."""
        cancelled = False
        while self._stop_task and not self._stop_task.done():
            try:
                await asyncio.wait({self._stop_task})
            except asyncio.CancelledError:
                cancelled = True
        if cancelled:
            raise asyncio.CancelledError

    async def unless_ended(self, work: Awaitable[T], timeout: float | None = None) -> T:
        """Do `work`, but give it up and raise RunEnded as soon as the run ends, or TimeoutError."""
        task = asyncio.ensure_future(work)
        ended = asyncio.create_task(self._ended.wait())
        try:
            await asyncio.wait({task, ended}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            self.check_running()
            if not task.done():
                raise TimeoutError(f"no success within {timeout:g} s")
            return task.result()
        finally:
            ended.cancel()
            if not task.done():
                task.cancel()
                await asyncio.wait({task}, timeout=1.0)
            if task.done() and not task.cancelled():
                task.exception()  # mark as retrieved

    async def finish(self) -> None:
        """End the run. Stops the belt if this run may have started it; see `stop_result`."""
        self._end("the run was left early")
        if self.start_attempted or self._may_run_from_before():
            self._begin_stop(time.monotonic())
        try:
            await self._wait_for_stop()
        finally:
            self._finished = True
            self._end_silence_watch()
            if self._poller:
                self._poller.cancel()
        await self._unwind(self._writing)

    @property
    def stop_begun(self) -> bool:
        return self._stop_task is not None

    @property
    def stop_result(self) -> StopResult | None:
        """How Stop went, or None when it was not sent or is still going on."""
        if self._stop_task and self._stop_task.done() and not self._stop_task.cancelled():
            return self._stop_task.result()
        return None


def _raw(data: bytes) -> str:
    return data.hex(" ") or "(empty)"


def _kmh(speed: Decimal) -> str:
    return f"{speed:.2f}".rstrip("0").rstrip(".")
