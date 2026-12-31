"""A run that the owner drives: start, faster, slower, stop, with live readings.

No terminal and no Bluetooth in here: `terminal` puts keys and a status line on it,
and the window of Epic 3 can use it the same way. Everything is written by the
`Controller`; this module decides when to ask it for which speed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from treadmill import fitshow, ftms, session
from treadmill.control import AT_REST, MAY_RESTART, CannotStart, Controller, Link, Superseded
from treadmill.session import Keyboard, Say

STEP_UNITS = 20  # 0.01 km/h for each key press
TRIES = 3
SLOW_START = 15.0  # seconds from start without "running" until the owner is told


@dataclass(frozen=True)
class Readings:
    """What the treadmill reported last."""

    state: str
    set_kmh: float | None  # what it says it is set to, not what the belt does
    elapsed_s: int | None
    distance_m: int | None
    waiting_kmh: float | None  # asked for, but not sent before the belt runs
    can_confirm: bool  # the owner may say now that the belt stands still


@dataclass(eq=False)  # each request is its own, even for the same speed
class _Request:
    units: int  # 0.01 km/h
    sent: bool = False


class Run:
    """One run on one connection. The methods without `async` are the owner's actions."""

    def __init__(
        self,
        link: Link,
        cap: float,
        *,
        record: Callable[..., None],
        say: Say,
        on_change: Callable[[], None] = lambda: None,
        **timeouts: float,
    ) -> None:
        self.controller = Controller(link, cap, record=record, say=say, show_raw=False, **timeouts)
        self.controller.on_change = on_change
        self._link, self._record, self._say = link, record, say
        self._cap = ftms.cap_units(cap)
        self._asked = ftms.MIN_UNITS  # what the next press counts from
        self._request: _Request | None = None  # the latest speed, until it is taken over or given up
        self._ready = False
        self._start_asked = False

    # --- the owner's actions ---

    def start(self) -> None:
        if self._too_late():
            return
        if self._start_asked or self.controller.start_attempted:
            self._say("You already asked for a start in this run, so it is not sent again.")
        elif not self._ready:
            self._say("Not ready yet: the app is still asking the treadmill for its state. Start was not sent.")
        else:
            self._start_asked = True
            self.controller.poke()

    def faster(self) -> None:
        self._change(STEP_UNITS)

    def slower(self) -> None:
        self._change(-STEP_UNITS)

    def stop(self, asked_at: float) -> None:
        """`asked_at`: the `time.monotonic()` of the owner's action."""
        self.controller.owner_stop(asked_at)

    def confirm_standstill(self, asked_at: float) -> None:
        self.controller.confirm_standstill(asked_at)

    def readings(self) -> Readings:
        c, waiting = self.controller, self._request
        return Readings(
            state=c.named_state,
            set_kmh=c.set_kmh,
            elapsed_s=c.monitor.elapsed_s,
            distance_m=c.monitor.distance_m,
            waiting_kmh=waiting.units / 100 if waiting and not waiting.sent and not c.has_ended else None,
            can_confirm=c.standstill_offered,
        )

    def _too_late(self) -> bool:
        if self.controller.has_ended:
            self._say("This run has ended, so nothing but Stop is sent any more. To go again, begin a new run.")
        return self.controller.has_ended

    def _change(self, by: int) -> None:
        if self._too_late():
            return
        c = self.controller
        if not c.start_attempted and ((c.state and c.state.code not in AT_REST) or c.set_kmh):
            self._say(
                "No speed is sent, because this app did not start the belt, and the treadmill is not at rest. "
                "Stop (Space) works."
            )
            return
        units = max(ftms.MIN_UNITS, min(self._asked + by, self._cap))
        if self._steps(units) == self._steps(self._asked):
            if by > 0:
                self._say(f"Not faster: the cap is {self._cap / 100:g} km/h. Nothing was sent.")
            else:
                self._say(f"Not slower: {ftms.SLOWEST}. Nothing was sent.")
            return
        self._asked = units
        self._request = _Request(units)
        if not self.controller.is_running:
            self._say(f"{units / 100:.1f} km/h waits: it is sent once the treadmill reports running.")
        self.controller.poke()

    def _steps(self, units: int) -> int:
        """The step that the write point would make of this speed."""
        unit = self.controller.unit or fitshow.MPH
        return min(unit.nearest_steps(ftms.kmh(units)), unit.steps_within(ftms.kmh(self._cap)))

    # --- the run itself ---

    async def conduct(self, keyboard: Keyboard | None = None, on_key: Callable[[str], None] | None = None) -> int:
        """The whole run, from connecting to disconnecting; returns the exit code."""
        return await session.conduct(
            self._link, self.controller, self._drive, session.RUN,
            record=self._record, say=self._say, keyboard=keyboard, on_key=on_key,
        )

    async def _drive(self) -> None:
        c = self.controller
        # The belt may still run from an earlier connection, so from here on the owner's Stop is
        # written even without a start. An error before start still sends none.
        c.stop_without_start = True
        tasks = []
        try:
            await c.unless_ended(c.look())
            self._ready = True
            problem = c.start_problem()
            self._say(f"Start is not possible now: {problem}." if problem else "Ready: the treadmill is at rest.")
            if c.state and c.state.code == fitshow.STOPPING:  # most likely from a Stop of an earlier run
                self._say(
                    f"{MAY_RESTART}, and it is sent if you press Space or Ctrl-C. "
                    "To leave without it, pull the power plug: the app then ends by itself."
                )
            tasks = [asyncio.create_task(work()) for work in (self._starting, self._sending)]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in tasks:
                if task.done():
                    task.result()  # raises what ended the run
        finally:
            for task in tasks:
                task.cancel()
            waiting = self._request
            if waiting and not waiting.sent:
                self._say(f"{waiting.units / 100:.1f} km/h was still waiting. It is cancelled and was never sent.")
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _starting(self) -> None:
        c = self.controller
        while True:
            await c.wait_for(lambda: self._start_asked)
            try:
                await c.start()
            except CannotStart as e:
                self._say(f"{e}.")
                self._start_asked = False
                continue
            if not await c.wait_for(lambda: c.is_running, SLOW_START):
                self._say(f"WARNING: the treadmill has not reported running within {SLOW_START:g} s after start.")
                await c.wait_for(lambda: c.is_running)
            self._say("The treadmill took over the start: it reports running.")
            await c.wait_for(lambda: False)  # until the run ends

    async def _sending(self) -> None:
        """Send the latest speed once the belt runs, and again if the treadmill does not take it over."""
        c = self.controller
        while True:
            await c.wait_for(lambda: self._request and c.start_attempted and c.is_running)
            request = self._request
            try:
                await self._send(request)
            except Superseded:
                continue
            if self._request is request:
                self._request = None

    async def _send(self, request: _Request) -> None:
        c = self.controller
        speed = f"{request.units / 100:.1f} km/h"

        def taken() -> None:
            self._say(f"The treadmill took over {speed}: it is set to {c.set_kmh:.1f} km/h.")

        def wanted() -> bool:
            return self._request is request

        for n in range(1, TRIES + 1):
            await c.wait_for(lambda: c.is_running or not wanted())
            if not wanted():
                raise Superseded
            request.sent = True
            problem = await c.try_speed(request.units / 100, wanted=wanted, taken=taken)
            if problem is None:
                return
            if not wanted():  # a key came in after the watch had ended
                raise Superseded
            again = " The app sends it again." if n < TRIES else ""
            self._say(f"Try {n} of {TRIES}: the treadmill did not take over {speed}: {problem}.{again}")
        now = c.set_kmh or 0
        # To 0.1 km/h, so that the next press counts from what the belt is set to.
        self._asked = max(ftms.MIN_UNITS, min(round(now * 10) * 10, self._cap))
        self._say(
            f"WARNING: {speed} did not work after {TRIES} tries and is given up. The treadmill says it is set to "
            f"{now:.1f} km/h. The run goes on, and Stop works as before."
        )
