"""The safety core: the one place that writes to the treadmill, and Stop.

`Controller._write` is the only caller of `link.write`. It enforces the speed
cap on the bytes themselves and lets nothing but Stop through once the run has
ended, whatever ended it.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol, TypeVar

from treadmill import ftms
from treadmill.gatt import Service

T = TypeVar("T")

MAX_TRIES = 3


class Link(Protocol):
    """A treadmill, real or simulated. `write` always goes to `2ad9` of `1826`."""

    simulated: bool
    services: list[Service]

    async def connect(self, on_drop: Callable[[], None]) -> None: ...

    async def subscribe(self, channel: str, on_data: Callable[[bytes], None]) -> None: ...

    async def write(self, data: bytes) -> None: ...

    async def close(self) -> None: ...


class RunEnded(Exception):
    """The run is over, so no command but Stop may be sent; the message says why."""


class CommandFailed(RunEnded):
    """A command was refused, not answered, or could not be written."""


class _WriteFailed(Exception):
    pass


@dataclass(frozen=True)
class StopResult:
    confirmed: bool
    detail: str


class _Exchange:
    """One command and the answer it is waiting for, across all its tries."""

    def __init__(self, data: bytes, name: str | None = None) -> None:
        self.data = data
        self.writes = 0
        # Answers that came while this one was waiting, but may belong to an
        # earlier command with the same code. Each allows one more try.
        self.absorbed = 0
        self._name = name
        self.expect_answer()

    def expect_answer(self) -> None:
        self.answer: asyncio.Future[ftms.Answer] = asyncio.get_running_loop().create_future()

    @property
    def name(self) -> str | None:
        return self._name or ftms.command_name(self.data)

    @property
    def may_try(self) -> bool:
        return self.writes < MAX_TRIES + self.absorbed

    @property
    def tries(self) -> str:
        return f"{self.writes} {'try' if self.writes == 1 else 'tries'}"

    @property
    def doubt(self) -> str:
        """What to add to a failure when an answer came that may have been its own."""
        if not self.absorbed:
            return ""
        return "; an answer came that may have belonged to this command or to an earlier one"


class Controller:
    def __init__(
        self,
        link: Link,
        cap_kmh: float = ftms.MAX_KMH,
        *,
        record: Callable[..., None] = lambda *a, **k: None,
        say: Callable[[str], None] = lambda text: None,
        write_timeout: float = 3.0,
        answer_timeout: float = 3.0,
        stop_try_timeout: float = 1.0,
        standstill_timeout: float = 10.0,
        unwind_timeout: float = 0.2,
        retry_delay: float = 0.1,
    ) -> None:
        self._cap = ftms.cap_units(cap_kmh)
        self._link = link
        self._record_to = record
        self._say_to = say
        self._write_timeout = write_timeout
        self._answer_timeout = answer_timeout
        self._stop_try_timeout = stop_try_timeout
        self._standstill_timeout = standstill_timeout
        self._unwind_timeout = unwind_timeout
        self._retry_delay = retry_delay

        self.monitor = ftms.Monitor()
        self.command_attempted = False
        self.start_attempted = False
        self.stopped_by_owner = False
        self.end_reason = ""
        self.closed = False  # set once the recording's last entry is due; later data is ignored

        self._ended = asyncio.Event()
        self._finished = False
        self._dropped = False
        self._lock = asyncio.Lock()
        self._sends: set[asyncio.Task] = set()  # queued and in-flight commands
        self._writing: asyncio.Task | None = None  # the link's current write
        self._unanswered: list[_Exchange] = []  # one entry per write, oldest first
        self._stop_task: asyncio.Task[StopResult] | None = None
        self._stop_asked_at = 0.0
        self._standstill: asyncio.Future[bool] | None = None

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

    # --- commands ---

    async def take_control(self) -> None:
        await self.send(ftms.TAKE_CONTROL)

    async def start(self) -> None:
        await self.send(ftms.START)

    async def pause(self) -> None:
        await self.send(ftms.PAUSE)

    async def resume(self) -> None:
        await self.send(ftms.START, "resume")  # the same bytes as start

    async def set_speed(self, kmh: float) -> None:
        await self.send(ftms.target_speed(ftms.speed_units(kmh)))

    async def send(self, data: bytes, name: str | None = None) -> None:
        """Queue one command and wait until the treadmill accepts it.

        `name` is what to call it, where the bytes alone do not say.
        Raises CommandFailed when it does not (which also ends the run), and
        RunEnded when Stop or a lost connection got there first.
        """
        data = bytes(data)
        if data == ftms.STOP:  # never queued behind anything
            self.request_stop()
            await self._wait_for_stop()
            return
        self.check_running()
        task = asyncio.create_task(self._send(data, name))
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

    async def _send(self, data: bytes, name: str | None) -> None:
        async with self._lock:
            exchange = _Exchange(data, name)
            while exchange.may_try:
                if exchange.writes:
                    await asyncio.sleep(self._retry_delay)
                absorbed = exchange.absorbed
                try:
                    answer = await self._try(exchange, self._write_timeout, self._answer_timeout)
                except _WriteFailed as e:
                    problem = f"could not be written ({exchange.tries}): {e}"
                    continue
                if answer is None:
                    if exchange.absorbed > absorbed:
                        # An answer did come, but it may have been an earlier
                        # command's. Sending again settles it.
                        continue
                    problem = f"was not answered within {self._answer_timeout:g} s"
                elif not answer.accepted:
                    problem = f"was refused: {answer.meaning}"
                else:
                    # The answer can overtake the write's own confirmation.
                    if self._writing and not self._writing.done():
                        await asyncio.wait({self._writing}, timeout=self._unwind_timeout)
                    return
                break
            reason = f"the command '{exchange.name}' {problem}{exchange.doubt}"
            self._end(reason)
            if self.start_attempted:
                self._begin_stop(time.monotonic())
            raise CommandFailed(reason)

    async def _try(
        self, exchange: _Exchange, write_timeout: float, answer_timeout: float, stopping: bool = False
    ) -> ftms.Answer | None:
        """Write once and wait for the answer; None when none came.

        Does not write when an earlier try has been answered in the meantime.
        """
        await self._unwind_write()
        answer = exchange.answer
        if answer.done():
            return answer.result()
        writing = self._writing = asyncio.create_task(self._write(exchange, stopping))
        writing.add_done_callback(lambda t: t.cancelled() or t.exception())  # never "not retrieved"
        await asyncio.wait({writing, answer}, timeout=write_timeout, return_when=asyncio.FIRST_COMPLETED)
        if answer.done():
            return answer.result()
        try:
            if not writing.done():
                await self._unwind_write()
                raise _WriteFailed(f"no confirmation within {write_timeout:g} s")
            if writing.cancelled():
                raise _WriteFailed("the write was cancelled")
            writing.result()
        except _WriteFailed as e:
            if answer.done():  # it did arrive after all
                return answer.result()
            self._record("write-failed", ftms.CONTROL, exchange.data, error=str(e))
            self._say(f"   write failed: {e}")
            raise
        await asyncio.wait({answer}, timeout=answer_timeout)
        return answer.result() if answer.done() else None

    async def _write(self, exchange: _Exchange, stopping: bool) -> None:
        """The write point. Nothing here awaits between the checks and the write."""
        if ftms.command_name(exchange.data) is None:
            raise ValueError(f"not an allowed command: {exchange.data.hex(' ') or '(empty)'}")
        units = ftms.target_units(exchange.data)
        if units is not None:
            if units < ftms.MIN_UNITS:
                raise ftms.LimitError(f"The speed must be at least {ftms.MIN_KMH} km/h, not {units / 100:g}")
            if units > self._cap:
                exchange.data = ftms.target_speed(self._cap)
                self._say(f"Speed lowered from {units / 100:g} to the cap, {self._cap / 100:g} km/h.")
        if not stopping:
            self.check_running()
        self.command_attempted = True
        if exchange.data == ftms.START:
            self.start_attempted = True
        extra = {}
        if stopping:
            extra["since_stop_ms"] = round((time.monotonic() - self._stop_asked_at) * 1000, 1)
        exchange.writes += 1
        self._unanswered.append(exchange)
        self._record("command", ftms.CONTROL, exchange.data, **extra)
        self._say(f"-> {exchange.name}  ({exchange.data.hex(' ')})")
        try:
            await self._link.write(exchange.data)
        except Exception as e:
            # Stays in `_unanswered`: bleak on macOS can raise an earlier write's
            # error here, so this one may have arrived and be answered.
            raise _WriteFailed(f"{type(e).__name__}: {e}") from e

    async def _unwind_write(self) -> None:
        """Cancel an unfinished write and give it a moment to clean up.

        bleak on macOS keeps one write future per characteristic, and a cancelled
        write removes it as it unwinds: a new write must not have begun by then.
        """
        if self._writing and not self._writing.done():
            self._writing.cancel()
            await asyncio.wait({self._writing}, timeout=self._unwind_timeout)

    # --- what the treadmill sends ---

    def on_data(self, channel: str, data: bytes) -> None:
        if self.closed:
            return
        data = bytes(data)
        if channel == ftms.CONTROL:
            self._record("answer", channel, data)
            self._on_answer(data)
            return
        self._record("notification", channel, data)
        words = self.monitor.feed(channel, data)
        if not self._finished:
            self._say(f"   {channel}  {words or 'not understood: ' + (data.hex(' ') or '(empty)')}")
        if channel == ftms.DATA and self._standstill and not self._standstill.done():
            frame = ftms.read_treadmill_data(data)
            if frame and frame.speed_kmh == 0:
                self._standstill.set_result(True)
        if channel == ftms.MACHINE_STATUS and data == b"\xff" and self.command_attempted:
            self._lost("the treadmill reports that control was lost")
        # Not "paused": our own Pause causes that one.
        if channel == ftms.MACHINE_STATUS and data in (b"\x03", b"\x02\x01"):
            if self.start_attempted and not self._ended.is_set():
                self._lost(f"the treadmill reports, without being asked: {self.monitor.state}")

    def _on_answer(self, data: bytes) -> None:
        raw = data.hex(" ") or "(empty)"
        answer = ftms.read_answer(data)
        if answer is None:
            self._say(f"<- not understood: {raw}")
            return
        # Oldest first, so a late answer to Pause is not taken for Stop's: both
        # commands have code 08.
        same_code = [e for e in self._unanswered if e.data[0] == answer.code]
        if not same_code:
            self._say(f"<- answer to a command that was not waiting for one: {raw}")
            return
        exchange, newest = same_code[0], same_code[-1]
        self._unanswered.remove(exchange)
        note = ""
        if newest is not exchange and not newest.answer.done():
            # The older write may never have reached the treadmill; then this is
            # the newer command's answer. It must not count as that, but the
            # newer command may be sent again to find out.
            newest.absorbed += 1
            note = f" (late, or the answer to '{newest.name}': cannot tell)"
        elif exchange.answer.done() or (self._ended.is_set() and exchange.data != ftms.STOP):
            note = " (late)"
        self._say(f"<- {exchange.name}: {answer.meaning}  ({raw}){note}")
        if not exchange.answer.done():
            exchange.answer.set_result(answer)

    def on_drop(self) -> None:
        if self._finished or self._dropped:
            return
        self._dropped = True
        self._say("The Bluetooth connection dropped.")
        if self._standstill and not self._standstill.done():
            self._standstill.set_result(False)
        self._lost("the Bluetooth connection dropped")

    def _lost(self, reason: str) -> None:
        if self._finished:
            return
        self._end(reason)
        if self.command_attempted:
            self._begin_stop(time.monotonic())

    # --- ending and Stop ---

    def _end(self, reason: str) -> bool:
        """Let no command but Stop through from here on. The first reason stands."""
        if self._ended.is_set():
            return False
        self.end_reason = reason
        self._ended.set()
        current = asyncio.current_task()
        for task in self._sends:
            if task is not current:
                task.cancel()
        return True

    def request_stop(self, asked_at: float | None = None, reason: str = "Stop was requested") -> None:
        """Stop the belt, ahead of everything. Returns at once; safe to repeat.

        `asked_at` is the `time.monotonic()` of the action that asked for it.
        """
        if self._finished:
            return
        self._end(reason)
        self._begin_stop(time.monotonic() if asked_at is None else asked_at)

    def owner_stop(self, asked_at: float) -> None:
        """The owner's Ctrl-C (or a closing terminal)."""
        if self._finished:
            return
        if not self._ended.is_set():
            self.stopped_by_owner = True
        if self.command_attempted:
            self.request_stop(asked_at, "you stopped it")
        else:
            self._end("you stopped it before any command was sent")

    def _begin_stop(self, asked_at: float) -> None:
        if self._stop_task is None:
            self._stop_asked_at = asked_at
            self._stop_task = asyncio.create_task(self._stop())

    async def _stop(self) -> StopResult:
        try:
            exchange = _Exchange(ftms.STOP)
            while exchange.may_try:
                if exchange.writes:
                    await asyncio.sleep(self._retry_delay)
                try:
                    answer = await self._try(
                        exchange, self._stop_try_timeout, self._stop_try_timeout, stopping=True
                    )
                except _WriteFailed as e:
                    problem = f"Stop could not be written: {e}"
                    continue
                if answer is None:
                    problem = "Stop was not answered"
                elif not answer.accepted:
                    problem = f"Stop was refused: {answer.meaning}"
                    exchange.expect_answer()  # this one has been read; the next try needs its own
                else:
                    return await self._wait_for_standstill()
            return StopResult(False, f"{problem} ({exchange.tries}){exchange.doubt}")
        except Exception as e:  # whatever it was, the belt may still be moving
            return StopResult(False, f"Stop failed: {type(e).__name__}: {e}")

    async def _wait_for_standstill(self) -> StopResult:
        if not self.start_attempted:
            return StopResult(True, "the treadmill accepted Stop; the belt was never started")
        if not self._dropped:
            # Created only now, so a frame from before Stop was accepted cannot count.
            self._standstill = asyncio.get_running_loop().create_future()
            self._say(
                "Waiting for the belt to report speed 0. If it keeps moving, pull the power plug."
            )
            await asyncio.wait({self._standstill}, timeout=self._standstill_timeout)
            if self._standstill.done() and self._standstill.result():
                return StopResult(True, "the treadmill accepted Stop and reports speed 0")
        if self._dropped:
            return StopResult(False, "Stop was accepted, but the connection dropped before the belt reported speed 0")
        return StopResult(
            False, f"Stop was accepted, but no report of speed 0 came within {self._standstill_timeout:g} s"
        )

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
        await self._unwind_write()

    @property
    def stop_result(self) -> StopResult | None:
        """How Stop went, or None when it was not sent or is still going on."""
        if self._stop_task and self._stop_task.done() and not self._stop_task.cancelled():
            return self._stop_task.result()
        return None
