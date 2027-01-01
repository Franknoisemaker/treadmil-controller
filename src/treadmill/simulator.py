"""A treadmill that exists only in memory: for rehearsals and tests.

Commands and questions follow fitshow-bytes.md, readings ftms-bytes.md, and it can
be told to misbehave. Speeds are kept and reported in 0.01 mph, as on the real one.
How it stops follows the recordings of 2026-12-30; `as_real` adds the rest of what they
show. Frames are named by their bytes; `SPEED` stands for any set-speed command.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Collection, Mapping

from treadmill import fitshow, ftms
from treadmill.gatt import Char, Service, full_uuid, short_uuid

SPEED = fitshow.SPEED
RANGE = b"\x50\x02\x64\x0a\x00"  # the real one's answer; it counts in tenths of a mile per hour
NEVER = math.inf
START_SPEED = 100  # 0.01 mph; the belt starts at 1 mph
METRES_PER_TICK = 1609.344 / 3600 / 100  # at 0.01 mph, in the one second that a tick counts for

_CHANNELS = {
    fitshow.SERVICE: {fitshow.NOTIFY: ("notify",), fitshow.WRITE: ("write-without-response",)},
    ftms.SERVICE: {
        ftms.TRAINING_STATUS: ("read", "notify"),
        ftms.DATA: ("notify",),
        ftms.MACHINE_STATUS: ("notify",),
    },
}


def key_of(data: bytes) -> bytes:
    """`SPEED` for any set-speed command, else the frame itself."""
    return SPEED if (fitshow.decode_frame(data) or b"")[:2] == SPEED else data


class SimulatedTreadmill:
    simulated = True

    def __init__(
        self,
        *,
        tick: float = 1.0,  # seconds between data frames; each one counts as one second
        latency: float = 0.02,  # seconds from a frame to its answer
        range_answer: bytes | None = RANGE,  # a payload; None: never answers
        state: int = fitshow.IDLE,  # before start
        speed: int = 0,  # 0.01 mph, before start
        answers: str | None = "echo",  # to commands: "echo", "odd" bytes, a "status" frame, or None
        silent: Collection[bytes] = (),  # frames obeyed but never answered
        write_errors: Mapping[bytes, int] = {},  # frame -> how many writes raise
        hangs: Mapping[bytes, int] = {},  # frame -> how many writes never return
        drop_on: bytes | None = None,  # the connection drops when this is written
        missing: Collection[str] = (),  # channels or whole services
        ignores_stop: int = 0,  # how many Stops it answers without obeying
        quiet_on_stop: Collection[str] = (),  # "state", "speed": no longer reported after Stop
        countdown: int = 0,  # ticks from start until the belt runs; drops speeds meanwhile
        countdown_ignores_stop: bool = False,  # answers Stop, but the countdown runs on
        stopping: float = 1,  # ticks from an obeyed Stop until it reports "ended"; NEVER is possible
        restarts_on_repeat: bool = False,  # a Stop repeated while stopping makes it start again
        reports_set_speed: bool = False,  # reports the speed it is set to, not the belt's
        moves_after_stop: int = 0,  # ticks from the first Stop until the belt starts again by itself
        ignores_speed: bool = False,  # answers speeds, but never applies them
        speed_factor: float = 1.0,  # how much faster than asked the belt runs
        slows_by: int = 200,  # 0.01 mph per tick
        as_real: bool = False,  # answers, frames and dropped speeds as in the recordings; idle after one Stop
        drops_after: int = 0,  # ticks from running until the connection drops, once; 0: never
        refuses_after_drop: int = 0,  # how many connects fail after that drop
    ) -> None:
        self.tick, self.latency = tick, latency
        self.range_answer = range_answer
        self.answers, self.silent = answers, set(silent)
        self.write_errors, self.hangs = dict(write_errors), dict(hangs)
        self.drop_on = drop_on
        self.ignores_stop, self.quiet_on_stop = ignores_stop, set(quiet_on_stop)
        self.countdown, self.countdown_ignores_stop = countdown, countdown_ignores_stop
        self.stopping, self.restarts_on_repeat = stopping, restarts_on_repeat
        self.reports_set_speed = reports_set_speed
        self.moves_after_stop = moves_after_stop
        self.ignores_speed, self.speed_factor, self.slows_by = ignores_speed, speed_factor, slows_by
        self.as_real = as_real
        self.drops_after, self.refuses_after_drop = drops_after, refuses_after_drop
        self.refuses = 0  # how many of the next connects fail
        self._briefly: int | None = None  # a speed sent during the countdown: reported once, then dropped
        self.services = [
            Service(full_uuid(s), tuple(Char(full_uuid(u), p) for u, p in chars.items() if u not in missing))
            for s, chars in _CHANNELS.items()
            if s not in missing
        ]
        self.writes: list[bytes] = []  # every write attempted, failed ones too
        self.connected = False
        self.quiet: set[str] = set()  # what it no longer reports: "state", "speed"
        self.state = state  # while neither running nor counting down
        self.running = False
        self.counting = 0  # ticks left of a countdown under way
        self.speed = speed  # 0.01 mph
        self.target = speed
        self.elapsed = 0
        self.distance = 0.0
        self._ends_in: float = 0  # ticks left of stopping
        self._repeat_starts_in = 0  # ticks until the belt starts because Stop was repeated
        self._hides_restart = False  # running, but still reported as stopping
        self._restart_in = 0
        self._subscribers: dict[str, Callable[[bytes], None]] = {}
        self._on_drop: Callable[[], None] = lambda: None
        self._ticker: asyncio.Task | None = None  # goes on without a connection, as the real belt does
        self._connection = 0  # counts them, so that nothing is delivered to a later one

    @property
    def commands(self) -> list[bytes]:
        """The writes that are not questions."""
        return [w for w in self.writes if w not in fitshow.QUESTIONS]

    async def connect(self, on_drop: Callable[[], None]) -> None:
        if self.refuses > 0:
            self.refuses -= 1
            raise ConnectionError("simulated: the treadmill cannot be reached")
        self._on_drop = on_drop
        self._subscribers.clear()
        self._connection += 1
        self.connected = True
        if self._ticker is None or self._ticker.done():
            self._ticker = asyncio.create_task(self._run())

    async def subscribe(self, channel: str, on_data: Callable[[bytes], None]) -> None:
        self._subscribers[channel] = on_data
        if channel == ftms.TRAINING_STATUS:
            self.send(channel, self._training_status())

    def _training_status(self) -> bytes:
        if self._connection > 1:
            if self.counting:
                return b"\x00\x0e"
            if self.running and not self._hides_restart:
                return b"\x00\x0d"
            if self._ends_in:
                return b"\x00\x0f"
        return b"\x00\x01"

    async def close(self) -> None:
        self.connected = False

    def drop(self) -> None:
        if self.connected:
            self.connected = False
            self._on_drop()

    def send(self, channel: str, data: bytes) -> None:
        if self.connected and channel in self._subscribers:
            self._subscribers[channel](data)

    def _send_later(self, channel: str, data: bytes) -> None:
        def deliver(connection: int = self._connection) -> None:
            if connection == self._connection:
                self.send(channel, data)

        asyncio.get_running_loop().call_later(self.latency, deliver)

    async def write(self, data: bytes) -> None:
        self.writes.append(data)
        key = key_of(data)
        if key == self.drop_on:
            self.drop()
        if not self.connected:
            raise ConnectionError("not connected")
        if self.write_errors.get(key, 0) > 0:
            self.write_errors[key] -= 1
            raise OSError("simulated write error")
        if self.hangs.get(key, 0) > 0:
            self.hangs[key] -= 1
            await asyncio.Event().wait()
        answer = self._answer_to(data)
        if answer is not None and key not in self.silent:
            self._send_later(fitshow.NOTIFY, answer)

    def _answer_to(self, data: bytes) -> bytes | None:
        """Obey a frame; returns the answer to it."""
        payload = fitshow.decode_frame(data)
        if payload is None:
            return None
        if data == fitshow.STATUS_QUESTION:
            return None if "state" in self.quiet else self.status_frame()
        if data == fitshow.RANGE_QUESTION:
            return None if self.range_answer is None else fitshow.encode_frame(self.range_answer)
        self._obey(data)
        if self.as_real and self.answers == "echo" and data == fitshow.START:
            return fitshow.encode_frame(b"\x53\x01" + bytes([self.countdown]))
        return {
            "echo": data, "odd": b"\xaa\x55", "status": self.status_frame(), None: None,
        }[self.answers]

    def status_frame(self) -> bytes:
        if self.counting:
            state = bytes([fitshow.COUNTDOWN, self.counting % 256])
        else:
            running = self.running and not self._hides_restart
            state = bytes([fitshow.RUNNING if running else self.state])
            if self.as_real and state[0] in (fitshow.RUNNING, fitshow.STOPPING):
                # Speed in tenths of a mile per hour, incline, elapsed seconds, and what is not known.
                state += bytes([self.target // 10, 0]) + self.elapsed.to_bytes(2, "little") + bytes(8)
        return fitshow.encode_frame(bytes([fitshow.STATUS]) + state)

    def _obey(self, data: bytes) -> None:
        if data == fitshow.START:
            self.target = self.target or START_SPEED
            self._ends_in = self._repeat_starts_in = 0
            self._hides_restart = False
            if self.countdown and not self.running:
                if not self.counting:
                    self.counting = self.countdown
                    self._announce(None, b"\x00\x0e")
            else:
                self._run_belt()
        elif data == fitshow.STOP:
            self.quiet |= self.quiet_on_stop
            if self.ignores_stop > 0:
                self.ignores_stop -= 1
            elif not (self.counting and self.countdown_ignores_stop):
                self._obey_stop()
                self._restart_in, self.moves_after_stop = self.moves_after_stop, 0
        elif (steps := fitshow.target_steps(data)) is not None and not self.ignores_speed:
            if self.running:
                self.target = steps * 10
                if not self.as_real:
                    self._announce(b"\x05" + self.target.to_bytes(2, "little"))
            elif self.counting and self.as_real:
                self._briefly = steps * 10

    def _obey_stop(self) -> None:
        """As in the recording belt-test-2026-12-30-171222, where Stop was repeated too soon."""
        if self._ends_in and self.restarts_on_repeat:
            self._ends_in, self._repeat_starts_in = 0, max(1, self.countdown)
            self._announce(None, b"\x00\x0e")
            return
        self._announce(b"\x02\x01", b"\x00\x0f")
        if self._ends_in or self._repeat_starts_in:
            return  # Stop changes nothing until it has ended, or has started again
        if self.running or self.counting or self.state not in (fitshow.IDLE, fitshow.ENDED):
            self.halt(fitshow.STOPPING)
            self._ends_in = self.stopping
            if not self.stopping:
                self._end()

    def _end(self) -> None:
        if self.state == fitshow.STOPPING:
            self.state = fitshow.IDLE if self.as_real else fitshow.ENDED
        self.target = 0
        if self.as_real:
            self.elapsed = 0
        self._announce(None, b"\x00\x01")

    def halt(self, state: int) -> None:
        """The belt runs down to a standstill, for whatever reason; `state` is what is reported."""
        self.running, self.counting, self.state = False, 0, state
        self._ends_in = self._repeat_starts_in = 0
        self._hides_restart = False

    def _run_belt(self) -> None:
        self.running = True
        self._announce(b"\x04", b"\x00\x0d")

    def _announce(self, machine: bytes | None, training: bytes | None = None) -> None:
        if machine:
            self._send_later(ftms.MACHINE_STATUS, machine)
        if training:
            self._send_later(ftms.TRAINING_STATUS, training)

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.tick)
            goal = round(self.target * self.speed_factor) if self.running else 0
            if self.reports_set_speed:
                self.speed, self._briefly = self._briefly or self.target, None
                self.elapsed += self.running  # the distance stays 0, as on the real one
            else:
                # Speeds up by at most 1 mph a second.
                self.speed = max(self.speed - self.slows_by, min(self.speed + 100, goal))
                if self.speed:
                    self.elapsed += 1
                    self.distance += self.speed * METRES_PER_TICK
            if "speed" not in self.quiet:
                self.send(ftms.DATA, self.data_frame())
            if self.running and self.drops_after:
                self.drops_after -= 1
                if not self.drops_after:
                    self.refuses = self.refuses_after_drop
                    self.drop()
            if self.counting:
                self.counting -= 1
                if not self.counting:
                    self._run_belt()
            if self._ends_in:
                self._ends_in -= 1
                if not self._ends_in:
                    self._end()
            if self._repeat_starts_in:
                self._repeat_starts_in -= 1
                if not self._repeat_starts_in:
                    self._hides_restart = True
                    self._run_belt()
            if self._restart_in:
                self._restart_in -= 1
                if not self._restart_in:
                    self.target = START_SPEED
                    self._ends_in = 0
                    self._run_belt()

    def data_frame(self) -> bytes:
        return (
            b"\x84\x05"
            + self.speed.to_bytes(2, "little")
            + int(self.distance).to_bytes(3, "little")
            + bytes(6)  # energy and heart rate: not simulated
            + self.elapsed.to_bytes(2, "little")
        )


class SimulatedFitShow:
    """Only what the status check needs: an idle treadmill with a FitShow channel."""

    simulated = True

    def __init__(
        self,
        *,
        answer: bytes | None = fitshow.encode_frame(b"\x51\x00"),  # to the status; None: never answers
        range_answer: bytes | None = fitshow.encode_frame(RANGE),
        tick: float = 1.0,  # seconds between data frames
        speed: int = 0,  # 0.01 mph, from the beginning
        moves_when_asked: bool = False,
        drops_when_asked: bool = False,
        services: list[Service] | None = None,
    ) -> None:
        self.answer, self.range_answer = answer, range_answer
        self.tick, self.speed = tick, speed
        self.moves_when_asked, self.drops_when_asked = moves_when_asked, drops_when_asked
        self.services = services if services is not None else [
            Service(
                full_uuid(fitshow.SERVICE),
                (
                    Char(full_uuid(fitshow.NOTIFY), ("notify",), 1),
                    Char(full_uuid(fitshow.WRITE), ("write-without-response",), 2),
                ),
            ),
            Service(full_uuid(ftms.SERVICE), (Char(full_uuid(ftms.DATA), ("notify",), 3),)),
        ]
        self.questions = 0  # about the status
        self.range_questions = 0
        self.connected = False
        self._subscribers: dict[str, Callable[[bytes], None]] = {}
        self._on_drop: Callable[[], None] = lambda: None
        self._ticker: asyncio.Task | None = None

    async def connect(self, on_drop: Callable[[], None]) -> None:
        self._on_drop, self.connected = on_drop, True
        self._ticker = asyncio.create_task(self._run())

    async def subscribe(self, char: Char, on_data: Callable[[bytes], None]) -> None:
        self._subscribers[short_uuid(char.uuid)] = on_data

    async def ask_status(self) -> None:
        self.questions += 1
        self._answer(self.answer)

    async def ask_range(self) -> None:
        self.range_questions += 1
        self._answer(self.range_answer)

    def _answer(self, answer: bytes | None) -> None:
        if self.drops_when_asked:
            self._on_drop()
        if self.moves_when_asked:
            self.speed = START_SPEED
        if answer is not None:
            self.send(fitshow.NOTIFY, answer)

    def send(self, channel: str, data: bytes) -> None:
        if channel in self._subscribers:
            self._subscribers[channel](data)

    async def close(self) -> None:
        self.connected = False
        if self._ticker:
            self._ticker.cancel()

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.tick)
            self.send(ftms.DATA, b"\x84\x05" + self.speed.to_bytes(2, "little") + bytes(11))
