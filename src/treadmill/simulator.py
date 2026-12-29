"""A treadmill that exists only in memory: for rehearsals and tests.

It follows ftms-bytes.md and can be told to misbehave. Commands are named by
their bytes; `SPEED` stands for any set-speed command.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection, Mapping

from treadmill import fitshow, ftms
from treadmill.gatt import Char, Service, full_uuid, short_uuid

SPEED = b"\x02"

_CHANNELS = {
    ftms.TRAINING_STATUS: ("read", "notify"),
    ftms.DATA: ("notify",),
    ftms.CONTROL: ("write", "indicate"),
    ftms.MACHINE_STATUS: ("notify",),
}


class SimulatedTreadmill:
    simulated = True

    def __init__(
        self,
        *,
        tick: float = 1.0,  # seconds between data frames; each one counts as one second
        latency: float = 0.02,  # seconds from a command to its answer
        refuse: Mapping[bytes, int] = {},  # command -> result code
        silent: Collection[bytes] = (),  # commands obeyed but never answered
        delays: Mapping[bytes, float] = {},  # command -> seconds until its answer
        write_errors: Mapping[bytes, int] = {},  # command -> how many writes raise
        hangs: Mapping[bytes, int] = {},  # command -> how many writes never return
        drop_on: bytes | None = None,  # the connection drops when this is written
        missing: Collection[str] = (),  # channels, or "1826" for the whole service
        ignores_stop: bool = False,  # accepts Stop, but the belt keeps running
        goes_quiet_on_stop: bool = False,  # accepts Stop, then sends no more data
        countdown: int = 0,  # ticks from start or resume until the belt runs; drops speeds meanwhile
        ignores_speed: bool = False,  # accepts speeds, but never applies them
    ) -> None:
        self.tick, self.latency = tick, latency
        self.refuse, self.silent, self.delays = dict(refuse), set(silent), dict(delays)
        self.write_errors, self.hangs = dict(write_errors), dict(hangs)
        self.drop_on = drop_on
        self.ignores_stop, self.goes_quiet_on_stop = ignores_stop, goes_quiet_on_stop
        self.countdown, self.ignores_speed = countdown, ignores_speed
        self.services = (
            []
            if ftms.SERVICE in missing
            else [
                Service(
                    full_uuid(ftms.SERVICE),
                    tuple(Char(full_uuid(u), p) for u, p in _CHANNELS.items() if u not in missing),
                )
            ]
        )
        self.writes: list[bytes] = []  # every write attempted, failed ones too
        self.connected = False
        self.controlled = self.running = self.quiet = False
        self.counting = 0  # ticks left of a countdown under way
        self.speed = self.target = 0  # 0.01 km/h
        self.elapsed = 0
        self.distance = 0.0
        self._subscribers: dict[str, Callable[[bytes], None]] = {}
        self._on_drop: Callable[[], None] = lambda: None
        self._ticker: asyncio.Task | None = None

    async def connect(self, on_drop: Callable[[], None]) -> None:
        self._on_drop = on_drop
        self.connected = True
        self._ticker = asyncio.create_task(self._run())

    async def subscribe(self, channel: str, on_data: Callable[[bytes], None]) -> None:
        self._subscribers[channel] = on_data
        if channel == ftms.TRAINING_STATUS:
            self.send(channel, b"\x00\x01")

    async def close(self) -> None:
        self.connected = False
        if self._ticker:
            self._ticker.cancel()

    def drop(self) -> None:
        if self.connected:
            self.connected = False
            self._on_drop()

    def send(self, channel: str, data: bytes) -> None:
        if self.connected and channel in self._subscribers:
            self._subscribers[channel](data)

    async def write(self, data: bytes) -> None:
        self.writes.append(data)
        key = SPEED if data[:1] == SPEED else data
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
        result = self.refuse.get(key) or self._obey(data)
        if key not in self.silent:
            answer = bytes([0x80, data[0], result])
            asyncio.get_running_loop().call_later(
                self.delays.get(key, self.latency), self.send, ftms.CONTROL, answer
            )

    def _obey(self, data: bytes) -> int:
        """Change the belt as commanded; returns the result code."""
        if data == ftms.TAKE_CONTROL:
            self.controlled = True
            return ftms.SUCCESS
        if not self.controlled:
            return 0x05
        if data == ftms.START:
            self.target = self.target or ftms.MIN_UNITS
            if self.countdown and not self.running:
                if not self.counting:
                    self.counting = self.countdown
                    self._announce(None, b"\x00\x0e")
            else:
                self._run_belt()
        elif data == ftms.STOP:
            self.quiet = self.goes_quiet_on_stop
            if not self.ignores_stop:
                self.running, self.counting, self.target = False, 0, 0
                self._announce(b"\x02\x01", b"\x00\x01")
        elif data == ftms.PAUSE:
            self.running, self.counting = False, 0
            self._announce(b"\x02\x02")
        else:
            units = ftms.target_units(data)
            if units is None:
                return 0x02
            if not ftms.MIN_UNITS <= units <= ftms.MAX_KMH * 100:
                return 0x03
            if not self.running and not self.counting:
                return 0x04
            if self.running and not self.ignores_speed:
                self.target = units
                self._announce(b"\x05" + data[1:])
        return ftms.SUCCESS

    def _run_belt(self) -> None:
        self.running = True
        self._announce(b"\x04", b"\x00\x0d")

    def _announce(self, machine: bytes | None, training: bytes | None = None) -> None:
        loop = asyncio.get_running_loop()
        if machine:
            loop.call_later(self.latency, self.send, ftms.MACHINE_STATUS, machine)
        if training:
            loop.call_later(self.latency, self.send, ftms.TRAINING_STATUS, training)

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.tick)
            goal = self.target if self.running else 0
            # Speeds up by at most 1 km/h a second and slows down by at most 2.
            self.speed = max(self.speed - 200, min(self.speed + 100, goal))
            if self.speed:
                self.elapsed += 1
                self.distance += self.speed / 360
            if not self.quiet:
                self.send(ftms.DATA, self.data_frame())
            if self.counting:
                self.counting -= 1
                if not self.counting:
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
        answer: bytes | None = fitshow.encode_frame(b"\x51\x00"),  # None: never answers
        tick: float = 1.0,  # seconds between data frames
        speed: int = 0,  # 0.01 km/h, from the beginning
        moves_when_asked: bool = False,
        drops_when_asked: bool = False,
        services: list[Service] | None = None,
    ) -> None:
        self.answer, self.tick, self.speed = answer, tick, speed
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
        self.questions = 0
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
        if self.drops_when_asked:
            self._on_drop()
        if self.moves_when_asked:
            self.speed = 100
        if self.answer is not None:
            self.send(fitshow.NOTIFY, self.answer)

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
