"""The safety core: the one place that writes to the treadmill, and Stop.

`Controller._write` is the only caller of `link.write`. It enforces the speed
cap on the bytes themselves and lets no command but Stop through once the run has
ended, whatever ended it. Questions still go through then: without them nobody
could tell whether Stop worked.

Commands and questions go over FitShow; speed, distance and time come over FTMS.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, TypeVar

from treadmill import fitshow, ftms
from treadmill.gatt import Service

T = TypeVar("T")

PULL_THE_PLUG = "PULL THE POWER PLUG NOW. The app cannot confirm that the belt has stopped."
KEEPS_TRYING = "The app goes on sending Stop. Pulling the plug also ends the app, because the connection drops."
LEARN_TRIES = 3
TOO_FAST_UNITS = 30  # 0.01 km/h above the speed asked for
FALLING_UNITS = 10  # 0.01 km/h; a belt that slows down by this much is not too fast yet
MAY_START = {fitshow.IDLE, fitshow.ENDED, fitshow.STOPPED}
ACTIVE = {fitshow.COUNTDOWN, fitshow.RUNNING}
AT_REST = MAY_START | {fitshow.ERROR, fitshow.SAFETY_KEY}
# What the treadmill says on 2ada without being asked, as FitShow states.
_MACHINE_STATES = {
    b"\x03": fitshow.State(fitshow.SAFETY_KEY),
    b"\x02\x01": fitshow.State(fitshow.STOPPED),
    b"\x02\x02": fitshow.State(fitshow.PAUSED),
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


class _WriteFailed(Exception):
    pass


class _GaveWay(Exception):
    """A question was not written, because Stop goes first."""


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


class Controller:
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
        poll_interval: float = 1.0,
        fresh_for: float = 3.0,  # how long a report counts as current
        too_fast_time: float = 3.0,
        stop_try_timeout: float = 1.0,  # Stop's write, and then its confirmation
        retry_delay: float = 0.1,  # after a Stop that could not be written
        plug_interval: float = 5.0,  # from a Stop action to the advice to pull the plug, and between those
        watch_time: float = 10.0,  # after Stop seemed confirmed
        unwind_timeout: float = 0.2,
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
        self._poll_interval = poll_interval
        self._fresh_for = fresh_for
        self._too_fast_time = too_fast_time
        self._stop_try_timeout = stop_try_timeout
        self._retry_delay = retry_delay
        self._plug_interval = plug_interval
        self._watch_time = watch_time
        self._unwind_timeout = unwind_timeout

        self.monitor = ftms.Monitor()
        self.state: fitshow.State | None = None  # the latest FitShow state
        self.unit: fitshow.SpeedUnit | None = None
        self.start_attempted = False
        self.was_active = False  # a countdown, a running state or a speed above 0 since start
        self.stopped_by_owner = False
        self.end_reason = ""
        self.stop_trouble = ""  # why the run failed although Stop may be confirmed in the end
        self.closed = False  # set once the recording's last entry is due; later data is ignored

        self._ended = asyncio.Event()
        self._finished = False
        self._dropped = False
        self._waiters: set[asyncio.Future] = set()  # see `_until`

        # Writing: one write at a time, except that Stop pushes the current one aside.
        self._lock = asyncio.Lock()  # held by a command until its state was asked
        self._write_lock = asyncio.Lock()
        self._sends: set[asyncio.Task] = set()  # queued and in-flight commands
        self._writing: asyncio.Task | None = None  # the link's current write
        self._stuck: asyncio.Task | None = None  # a cancelled write that would not end
        self._answers: list[bytes] | None = None  # frames since a command, while it waits for them

        # What the treadmill reported, and when.
        self._range_raw: bytes | None = None
        self._speed: int | None = None  # 0.01 km/h
        self._speed_at = 0.0
        self._state_at = 0.0
        self._question_ids = 0
        self._asked = 0  # the latest state question that may have arrived
        self._asked_at: float | None = None  # when, until its answer comes
        self._answered = 0  # the state question that `state` came after
        self._poller: asyncio.Task | None = None
        self._ask_soon = False

        # The belt after start.
        self._pause_expected = self._resumed = False
        self._asked_speed = ftms.MIN_UNITS  # 0.01 km/h; what "too fast" is measured against
        self._falling_from: int | None = None
        self._too_fast_timer: asyncio.TimerHandle | None = None

        # Stop. An "action" is what asks for it: the owner, the test's end, a failure, a moving belt.
        self._stop_task: asyncio.Task[StopResult] | None = None
        self._stop_asked_at = 0.0
        self._stop_due = False  # an action whose Stop has not been written yet
        self._stop_writing = False
        self._stop_written = False  # since the latest action, without an error
        self._stop_began_at = 0.0
        self._asked_before_stop = 0
        self._watching = False
        self._plug_timer: asyncio.TimerHandle | None = None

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

    # --- before start ---

    async def learn(self) -> None:
        """Ask for the state and the speed range, and wait for a speed report.

        Raises CannotStart when they do not allow a start. From here on the state
        is asked for all the time.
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
        self._check_start()

    def _check_start(self) -> None:
        """Raise CannotStart unless the unit is known and the belt is known to be at rest."""
        now = time.monotonic()
        problem = ""
        if self.state is None:
            problem = "the treadmill did not report its state"
        elif self.state.code not in MAY_START:
            problem = f"the treadmill reports: {self.state}"
        elif now - self._state_at > self._fresh_for:
            problem = f"the treadmill no longer reports its state; the last one was: {self.state}"
        elif self._speed is None:
            problem = "the treadmill does not report its speed"
        elif self._speed:
            problem = f"the belt is already moving, at {self._speed / 100:g} km/h"
        elif now - self._speed_at > self._fresh_for:
            problem = "the treadmill no longer reports its speed"
        elif self.unit is None:
            if self._range_raw is None:
                problem = "the treadmill did not say its speed range"
            elif fitshow.read_range(self._range_raw) is None:
                problem = f"the treadmill's speed range cannot be read ({self._range_raw.hex(' ')})"
            else:
                problem = f"the treadmill's speed range ({self._range_raw.hex(' ')}) fits neither km/h nor mph"
            problem += ", so a speed could be 60% too fast"
        if problem:
            raise CannotStart(f"{problem}. Start was not sent")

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
                    "the treadmill no longer reports its speed, so a belt that is too fast would go unnoticed"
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

    async def pause(self) -> None:
        await self.send(fitshow.PAUSE)

    async def resume(self) -> None:
        await self.send(fitshow.START, "resume")  # the same bytes as start

    async def set_speed(self, kmh: float) -> None:
        units = ftms.speed_units(kmh)
        if self.unit is None:
            raise ValueError("the treadmill's speed unit is not known")
        steps = self.unit.nearest_steps(Decimal(units) / 100)
        await self.send(fitshow.target_speed(steps), asked_units=units)

    async def send(self, data: bytes, name: str | None = None, asked_units: int | None = None) -> None:
        """Write one command, once, then show its answer and the state after it.

        `name` is what to call it, where the bytes alone do not say.
        Raises CommandFailed when it cannot be written (which also ends the run),
        and RunEnded when Stop or a lost connection got there first.
        """
        data = bytes(data)
        if data == fitshow.STOP:  # never queued behind anything
            self.request_stop()
            await self._wait_for_stop()
            return
        self.check_running()
        task = asyncio.create_task(self._send(_Message(data, name, asked_units)))
        self._sends.add(task)
        task.add_done_callback(self._sends.discard)
        try:
            await asyncio.wait({task})
        finally:
            task.cancel()
        if task.cancelled():
            raise RunEnded(self.end_reason)
        task.result()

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
        """Write a command or a question, once. Raises _WriteFailed or _GaveWay."""
        async with self._write_lock:
            self._give_way(message)
            await self._unwind(self._writing)
            self._give_way(message)
            writing = self._writing = self._begin_write(message)
            await asyncio.wait({writing}, timeout=timeout)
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
            problem = "Stop goes first"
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
        if steps is None and message.data not in (fitshow.START, fitshow.PAUSE):
            raise ValueError(f"not an allowed command: {message.data.hex(' ') or '(empty)'}")
        self.check_running()
        if message.data == fitshow.START:
            message.name = message.name or "start"
            if self.start_attempted:
                self._resumed = True
            else:
                self._check_start()
                self.start_attempted = True
            return
        # Without a start there would be no Stop at the end either.
        if not self.start_attempted or self.unit is None:
            raise ValueError("no command may be sent before start")
        if steps is None:
            message.name = message.name or "pause"
            self._pause_expected, self._resumed = True, False
            return
        unit = self.unit
        if steps < unit.lowest:
            raise ftms.LimitError(f"The speed must be at least {ftms.MIN_KMH} km/h, not {unit.kmh(steps):.2f}")
        cap = Decimal(self._cap) / 100
        if unit.kmh(steps) > cap:
            lowered = unit.steps_within(cap)
            self._say(
                f"Speed lowered from {_kmh(unit.kmh(steps))} to {_kmh(unit.kmh(lowered))} km/h: "
                f"the cap is {_kmh(cap)} km/h."
            )
            steps = lowered
            message.data = fitshow.target_speed(steps)
        own = "" if unit is fitshow.KMH else f", {steps / 10:g} {unit.name}"
        message.name = f"set speed {_kmh(unit.kmh(steps))} km/h{own}"
        asked = message.asked_units if message.asked_units is not None else int(unit.kmh(steps) * 100)
        self._speed_asked(min(asked, self._cap))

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
        if self.closed:
            return
        data = bytes(data)
        if channel == fitshow.NOTIFY:
            self._record("answer", channel, data)
            self._on_fitshow(data)
        else:
            self._record("notification", channel, data)
            words = self.monitor.feed(channel, data) or f"not understood: {_raw(data)}"
            if channel == ftms.DATA:
                words += f"  [{self.named_state}]"
            if not self._finished:
                self._say(f"   {channel}  {words}")
            if channel == ftms.DATA:
                self._on_speed(data)
            elif channel == ftms.MACHINE_STATUS and data in _MACHINE_STATES:
                self._on_state(_MACHINE_STATES[data])
        self._notify()

    @property
    def named_state(self) -> str:
        """The state in words. FTMS only says it until FitShow has."""
        return str(self.state) if self.state else self.monitor.state

    def _on_fitshow(self, data: bytes) -> None:
        now = time.monotonic()
        state = fitshow.read_state(data)
        if not self._finished:
            self._say(f"<- {fitshow.NOTIFY}  {_raw(data)}" + (f"  (state: {state})" if state else ""))
        polled = state and self._asked_at is not None and now - self._asked_at <= self._poll_interval
        if self._answers is not None and not polled:
            self._answers.append(data)
        if state:
            self._asked_at = None
            self.state, self._state_at, self._answered = state, now, self._asked
            if self._watching and state.code in ACTIVE:
                self._moved_again(f"the treadmill reports: {state}")
            self._on_state(state)
        elif fitshow.is_range(data) and not self.start_attempted:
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
        """End the run when the treadmill ended it, or somebody at the treadmill did."""
        if not self.start_attempted:
            return
        if state.code in ACTIVE:
            self.was_active = True
            if self._resumed:
                self._pause_expected = False
            return
        if self._ended.is_set():
            return
        if state.code == fitshow.PAUSED:
            ended = not self._pause_expected
        elif state.code in MAY_START:
            ended = self.was_active  # before that, it is still about the time before start
        else:
            ended = state.code in (fitshow.ERROR, fitshow.SAFETY_KEY)
        if ended:
            self._lost(f"the treadmill reports, without a command from this app: {state}")

    def _on_speed(self, data: bytes) -> None:
        frame = ftms.read_treadmill_data(data)
        if frame is None or frame.speed_kmh is None:
            return
        self._speed, self._speed_at = round(frame.speed_kmh * 100), time.monotonic()
        if self._speed:
            self.was_active = self.was_active or self.start_attempted
            if self._watching:
                self._moved_again(f"the belt moves at {self._speed / 100:g} km/h")
        self._check_too_fast()

    # --- too fast ---

    def _speed_asked(self, units: int) -> None:
        lower = units < self._asked_speed
        self._asked_speed, self._falling_from = units, None
        if lower or not self._over_limit():
            self._clear_too_fast()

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
                f"the belt is too fast: it reports {self._speed / 100:g} km/h, "
                f"but {self._asked_speed / 100:g} km/h was asked for"
            )

    # --- ending ---

    def on_drop(self) -> None:
        if self._finished or self._dropped:
            return
        self._dropped = True
        self._say("The Bluetooth connection dropped.")
        self._lost("the Bluetooth connection dropped")
        self._notify()

    def _lost(self, reason: str) -> None:
        if self._finished:
            return
        first = self._end(reason)
        if self.start_attempted:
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
        """The owner's Ctrl-C (or a closing terminal). Again, it sends Stop again at once."""
        if self._finished:
            return
        if not self._ended.is_set():
            self.stopped_by_owner = True
        if not self.start_attempted:
            self._end("you stopped it before the belt was started")
        elif self._stop_task is None:
            self.request_stop(asked_at, "you stopped it")
        else:
            self._stop_action(asked_at)

    def _begin_stop(self, asked_at: float) -> None:
        if self._stop_task is None:
            self._stop_action(asked_at)
            self._stop_task = asyncio.create_task(self._stop())

    def _stop_action(self, asked_at: float) -> None:
        """Have Stop written at once; whatever was reported before does not confirm it."""
        if self._stop_due or (self._stop_task and self._stop_task.done()):
            return
        self._stop_asked_at = asked_at
        self._stop_due = True
        self._stop_written = False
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
        self._say(PULL_THE_PLUG)
        self._say(KEEPS_TRYING)

    def _trouble(self, what: str) -> None:
        self.stop_trouble = self.stop_trouble or what

    def _moved_again(self, what: str) -> None:
        self._trouble(f"after Stop seemed to have worked, {what}")
        self._stop_action(time.monotonic())
        self._say(f"Sending Stop again: {what}.")
        self._say(PULL_THE_PLUG)
        self._say(KEEPS_TRYING)

    def _stop_begins(self) -> dict[str, object]:
        """Called as a Stop is written; returns what to record with it."""
        if not self._stop_due:
            return {"repeat": True}
        self._stop_due = False
        self._stop_began_at = time.monotonic()
        self._asked_before_stop = self._asked
        return {"since_stop_ms": round((self._stop_began_at - self._stop_asked_at) * 1000, 1)}

    async def _stop(self) -> StopResult:
        """Send Stop until it is confirmed or the connection is gone."""
        try:
            while True:
                try:
                    if await self._stop_once():
                        return StopResult(
                            True, f"the treadmill reports speed 0 and: {self.state}, for {self._watch_time:g} s"
                        )
                except Exception as e:  # whatever it was, the belt may still be moving
                    self._say(f"Stop failed: {type(e).__name__}: {e}")
                    await asyncio.sleep(self._retry_delay)
                if self._dropped:
                    return StopResult(False, "The connection dropped before Stop was confirmed")
        finally:
            self._watching = False
            self._clear_plug_timer()

    async def _stop_once(self) -> bool:
        """Write Stop and wait for its confirmation; True when the belt then stayed still."""
        written = await self._write_stop()
        if self._dropped or self._stop_due:
            return False
        asked = self._asked
        self._ask_now()
        await self._until(
            lambda: self._confirmed() or self._stop_due or self._dropped,
            self._stop_try_timeout if written else self._retry_delay,
        )
        if self._dropped or self._stop_due:
            return False
        if written:
            self._say_state_after("stop", asked)
        return self._confirmed() and await self._watch()

    async def _write_stop(self) -> bool:
        """Write Stop once, pushing any other write aside. False when that failed."""
        message = _Message(fitshow.STOP, "stop")
        self._stop_writing = True  # before unwinding, so that no question starts meanwhile
        try:
            await self._unwind(self._writing)
            writing = self._writing = self._begin_write(message)
            await self._until(
                lambda: writing.done() or (message.begun and (self._stop_due or self._dropped)),
                self._stop_try_timeout,
            )
            if not writing.done() and self._stop_due:
                return False  # the next one pushes this one aside
            await self._check_written(message, writing, self._stop_try_timeout)
        except _WriteFailed:
            return False
        finally:
            self._stop_writing = False
        if not self._stop_due:
            self._stop_written = True
        return True

    def _confirmed(self) -> bool:
        """Whether reports from after the latest Stop action, still current, show a standstill."""
        now = time.monotonic()
        return (
            self._stop_written
            and not self._stop_due
            and self.state is not None
            and self.state.code in AT_REST
            and self._answered > self._asked_before_stop
            and now - self._state_at <= self._fresh_for
            and self._speed == 0
            and self._speed_at >= self._stop_began_at
            and now - self._speed_at <= self._fresh_for
        )

    async def _watch(self) -> bool:
        """True when the belt stays still, and is reported to, for the whole watch."""
        self._watching = True
        self._clear_plug_timer()
        self._say(
            f"Stop seems to have worked. Watching the belt for {self._watch_time:g} s; "
            "if it moves, pull the power plug."
        )
        end = time.monotonic() + self._watch_time
        while self._confirmed() and not self._dropped:
            now = time.monotonic()
            if now >= end:
                return True
            stale = min(self._state_at, self._speed_at) + self._fresh_for
            await self._until(
                lambda: self._dropped or not self._confirmed(), min(end, stale + 0.001) - now
            )
        self._watching = False
        if not self._stop_due and not self._dropped:
            what = "stopped reporting" if self.state.code in AT_REST else f"reported: {self.state}"
            self._trouble(f"after Stop seemed to have worked, the treadmill {what}")
            self._say(f"Not confirmed after all: the treadmill {what}. Sending Stop again.")
            self._set_plug_timer(self._plug_interval)
        return False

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

    async def unless_ended(self, work: Awaitable[T]) -> T:
        """Do `work`, but give it up and raise RunEnded as soon as the run ends."""
        task = asyncio.ensure_future(work)
        ended = asyncio.create_task(self._ended.wait())
        try:
            await asyncio.wait({task, ended}, return_when=asyncio.FIRST_COMPLETED)
            self.check_running()
            return task.result()
        finally:
            ended.cancel()
            if not task.done():
                task.cancel()
                await asyncio.wait({task}, timeout=1.0)
            if task.done() and not task.cancelled():
                task.exception()  # mark as retrieved

    async def finish(self) -> None:
        """End the run. Stops the belt if start was ever attempted; see `stop_result`."""
        self._end("the run was left early")
        if self.start_attempted:
            self._begin_stop(time.monotonic())
        try:
            await self._wait_for_stop()
        finally:
            self._finished = True
            if self._poller:
                self._poller.cancel()
        await self._unwind(self._writing)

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
