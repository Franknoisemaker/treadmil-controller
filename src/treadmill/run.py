"""A run that the owner drives: start, faster, slower, stop, reconnect, with live readings.

A run outlives its connection: after a drop it waits until the owner reconnects or
leaves. Each connection has its own `Controller`, and the old one is finished before the
next connects, so nothing that was waiting or under way can be sent later.

No terminal and no Bluetooth in here: `terminal` puts keys and a status line on it,
and the window of Epic 3 can use it the same way. Everything is written by the
`Controller`; this module decides when to ask it for which speed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from treadmill import fitshow, ftms, session
from treadmill.control import (
    AT_REST, CANNOT_STOP, MAY_RESTART, CannotStart, Controller, Link, RunEnded, Superseded,
)
from treadmill.session import Keyboard, Say

STEP_UNITS = 20  # 0.01 km/h for each key press
TRIES = 3
SLOW_START = 15.0  # seconds from start without "running" until the owner is told
ATTEMPT_TIMEOUT = 30.0  # seconds for a whole attempt to reconnect
HOW_TO_GO_ON = "Press r to reconnect, or Ctrl-C to leave."
CHECK_BEFORE_RECONNECT = (
    "Check that the treadmill is switched on and in range, and that no other app (FitShow, Kinomap) "
    "is connected to it."
)
LEFT = "you left while the treadmill was not connected"
STOP_UNCONFIRMED = (
    "Before the connection dropped, Stop was NOT CONFIRMED. The app does not send it again by itself. "
    "The Stop key is Space."
)
# Where the connection stands.
CONNECTING, CONNECTED, LOST, RECONNECTING = "connecting", "connected", "lost", "reconnecting"


@dataclass(frozen=True)
class Readings:
    """What the treadmill reported last."""

    state: str
    set_kmh: float | None  # what it says it is set to, not what the belt does
    elapsed_s: int | None
    distance_m: int | None
    waiting_kmh: float | None  # asked for, but not sent before the belt runs
    can_confirm: bool  # the owner may say now that the belt stands still
    lost: bool = False  # not connected: all of the above is old
    reconnecting: bool = False  # the same, while the app tries
    silent: bool = False  # connected, but nothing is heard: old as well


@dataclass(eq=False)  # each request is its own, even for the same speed
class _Request:
    units: int  # 0.01 km/h
    sent: bool = False


class Run:
    """One run, over as many connections as it takes. The methods without `async` are the owner's actions."""

    def __init__(
        self,
        link: Link,
        cap: float,
        *,
        record: Callable[..., None],
        say: Say,
        on_change: Callable[[], None] = lambda: None,
        attempt_timeout: float = ATTEMPT_TIMEOUT,
        **timeouts: float,
    ) -> None:
        self._link, self._record, self._say = link, record, say
        self.on_change = on_change
        self._attempt_timeout = attempt_timeout
        self._timeouts = timeouts
        self._cap_kmh, self._cap = cap, ftms.cap_units(cap)
        self._has_standstill_key = False
        self._connection = CONNECTING
        self._attempts = 0
        self._attempting: Controller | None = None
        self._left = False
        self._terminal_closed = False
        self._wake = asyncio.Event()  # the owner decided something while there is no connection
        self.earlier_trouble = ""  # with Stop, on connections before this one
        self._stop_unconfirmed = False  # when the last connection dropped
        self._begin_anew()
        self.controller = self._new_controller()  # of this connection, or of the last one that worked

    def _begin_anew(self) -> None:
        """Nothing of what the owner asked for on one connection counts on the next."""
        self._asked = ftms.MIN_UNITS  # what the next press counts from
        self._request: _Request | None = None  # the latest speed, until it is taken over or given up
        self._ready = False
        self._start_asked = False

    def _new_controller(self, **how: bool) -> Controller:
        c = Controller(
            self._link, self._cap_kmh, record=self._record, say=self._say, show_raw=False, outlives_drops=True,
            **how, **self._timeouts,
        )
        c.on_change = self._changed
        c.on_connected = lambda: self._is_connected(c)
        c.on_lost = self._is_lost
        c.on_taken_over = self._has_taken_over
        c.has_standstill_key = self._has_standstill_key
        return c

    def _changed(self) -> None:
        self.on_change()

    # --- the owner's actions ---

    def start(self) -> None:
        if self._not_connected() or self._too_late():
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
        """`asked_at`: the `time.monotonic()` of the owner's action. Without a connection the run goes on."""
        if self._connection == LOST:
            self._say(f"NOT CONNECTED, so Stop cannot be sent. {CANNOT_STOP} {HOW_TO_GO_ON}")
        elif self._connection == RECONNECTING:
            self._say(
                f"NOT CONNECTED yet, so Stop cannot be sent. {CANNOT_STOP} "
                "Press Space again once the app is connected."
            )
        else:
            self.controller.owner_stop(asked_at)

    def confirm_standstill(self, asked_at: float) -> None:
        self.controller.confirm_standstill(asked_at)

    def reconnect(self) -> None:
        """One press is one attempt."""
        if self._connection == LOST:
            self._connection = RECONNECTING
            self._say("Reconnecting ...")
            self._wake.set()
            self._changed()
        elif self._connection == CONNECTED:
            self._say("The app is connected, so there is nothing to reconnect.")
        else:
            self._say("The app is already trying to connect.")

    def leave(self) -> None:
        """End the app while there is no connection; with one, stop first: see `owner_stop`."""
        if self._connection not in (LOST, RECONNECTING):
            return
        self._left = True
        if self._attempting:
            self._attempting.owner_stop(0)  # not connected, so this only gives the attempt up
        self._wake.set()

    def owner_stop(self, asked_at: float) -> None:
        """Ctrl-C and everything else that means "stop and leave"."""
        if self._connection in (LOST, RECONNECTING):
            self.leave()
        else:
            self.controller.owner_stop(asked_at)

    def terminal_closed(self, at: float) -> None:
        """Nobody can press a key any more, so nobody can reconnect either."""
        self._terminal_closed = True
        self.leave()
        self.controller.terminal_closed(at)

    def set_standstill_key(self, works: bool) -> None:
        self._has_standstill_key = self.controller.has_standstill_key = works

    def readings(self) -> Readings:
        c, waiting = self.controller, self._request
        return Readings(
            state=c.named_state,
            set_kmh=c.set_kmh,
            elapsed_s=c.monitor.elapsed_s,
            distance_m=c.monitor.distance_m,
            waiting_kmh=waiting.units / 100 if waiting and not waiting.sent and not c.has_ended else None,
            can_confirm=c.standstill_offered,
            lost=self._connection in (LOST, RECONNECTING),
            reconnecting=self._connection == RECONNECTING,
            silent=c.silent,
        )

    def _not_connected(self) -> bool:
        lost = self._connection in (LOST, RECONNECTING)
        if lost:
            how = HOW_TO_GO_ON if self._connection == LOST else "The app is trying to reconnect."
            self._say(f"Not connected, so nothing was sent, and it is not remembered. {how}")
        return lost

    def _too_late(self) -> bool:
        if self.controller.has_ended:
            self._say("This run has ended, so nothing but Stop is sent any more. To go again, begin a new run.")
        return self.controller.has_ended

    def _change(self, by: int) -> None:
        if self._not_connected() or self._too_late():
            return
        c = self.controller
        at_rest = c.state and c.state.code in AT_REST and not c.set_kmh
        if not c.start_attempted and c.started_in_this_run and not at_rest:
            # The belt may run at any speed, so there is nothing yet to count from.
            self._say(
                "No speed is sent: the treadmill has not yet reported a running belt and its set speed since the app "
                "reconnected. Press again when it has. Stop (Space) works."
            )
            return
        if c.start_attempted and (problem := c.unit_problem()):
            if not self._ready:
                problem = "the app is still asking the treadmill for its speed range. Press again in a moment"
            self._say(f"No speed is sent: {problem}. Stop (Space) works.")
            return
        if not c.start_attempted and ((c.state and c.state.code not in AT_REST) or c.set_kmh):
            self._say(
                "No speed is sent, because this app did not start the belt, and the treadmill is not at rest. "
                "Stop (Space) works."
            )
            return
        units = max(ftms.MIN_UNITS, min(self._asked + by, self._cap))
        above_cap = self._asked > self._cap  # only a belt that was taken over can be
        while by < 0 and not above_cap and units > ftms.MIN_UNITS and self._steps(units) == self._steps(self._asked):
            units = max(ftms.MIN_UNITS, units + by)  # the cap's own step can be the one below it too
        if (above_cap and by > 0) or (not above_cap and self._steps(units) == self._steps(self._asked)):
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

    def _count_from(self, kmh: float) -> None:
        """Have the next press count from what the belt is set to, to 0.1 km/h."""
        self._asked = max(ftms.MIN_UNITS, round(kmh * 10) * 10)

    # --- the connection; the first three are called by the controller, at once ---

    def _is_connected(self, c: Controller) -> None:
        again = self._connection == RECONNECTING
        self.controller, self._attempting, self._connection = c, None, CONNECTED
        if again:
            self._begin_anew()
            self._record("reconnect-result", attempt=self._attempts, connected=True)
            self._say("Connected again. Nothing from before the drop is sent. The app asks the treadmill for its state.")
            if self._stop_unconfirmed:
                self._say(STOP_UNCONFIRMED)

    def _is_lost(self) -> None:
        c = self.controller
        if c.stop_begun:
            self._stop_unconfirmed = True
            self.earlier_trouble = (
                self.earlier_trouble or c.stop_trouble or "the connection dropped before Stop was confirmed"
            )
        elif self._start_asked or (c.state and c.state.code in AT_REST):
            self._stop_unconfirmed = False  # that Stop was for an earlier movement
        if request := self._request:
            how = "was sent, but not confirmed yet" if request.sent else "was still waiting"
            self._say(f"{request.units / 100:.1f} km/h {how}. It is cancelled and will not be sent later.")
        if self._start_asked and not c.start_attempted:
            self._say("The start you asked for was not sent. It is cancelled.")
        self._begin_anew()
        if self._terminal_closed:
            return  # nobody is there to reconnect, so this ends the run
        self._connection = LOST
        self._say(f"CONNECTION LOST. The speed and state shown are old. {HOW_TO_GO_ON}")

    def _has_taken_over(self) -> None:
        c = self.controller
        if self._request:
            self._say(f"{self._request.units / 100:.1f} km/h was still waiting. It is cancelled and was never sent.")
            self._request = None
        self._count_from(c.set_kmh)
        moving = "The belt is moving" if c.is_running else f"The belt is about to move ({c.state})"
        self._say(
            f"{moving}. The treadmill is set to {c.set_kmh:.1f} km/h. "
            "You can change the speed or stop (Space) without a new start."
        )

    async def reconnected(self) -> bool:
        """After a drop: wait for the owner, and try once for each time they ask."""
        if self._connection not in (LOST, RECONNECTING):
            return False
        self.controller.closed = True
        await session.close(self._link, self._say)
        while True:
            await self._wake.wait()
            self._wake.clear()
            if self._left:
                raise RunEnded(LEFT)
            if await self._try_to_reconnect():
                return True

    async def _try_to_reconnect(self) -> bool:
        self._attempts += 1
        self._record("reconnect", attempt=self._attempts)
        c = self._attempting = self._new_controller(
            reconnecting=True, started_before=self.controller.started_in_this_run
        )
        why = "the app was cancelled"
        try:
            await c.unless_ended(session.connect(self._link, c, self._say), self._attempt_timeout)
        except Exception as e:
            ours = isinstance(e, (RunEnded, session.CannotBegin))
            why = str(e) if ours else "it took too long" if isinstance(e, TimeoutError) else session.describe(e)
            why = LEFT if self._left else why.removeprefix("could not connect: ")  # the message says it already
        finally:
            self._attempting = None
            if not c.connected:
                # First, so that disconnecting does not look like a drop.
                await c.finish()
                c.closed = True
                self._record("reconnect-result", attempt=self._attempts, connected=False, reason=why)
                await session.close(self._link, self._say)
            elif asyncio.current_task().cancelling():
                await c.finish()  # sends Stop if the belt may be moving
        if c.connected:
            return True
        if not self._left:
            self._connection = LOST
            plug = f"{CANNOT_STOP} " if c.started_in_this_run else ""
            self._say(f"Could not reconnect: {why}. {CHECK_BEFORE_RECONNECT} {plug}{HOW_TO_GO_ON}")
            self._changed()
        return False

    # --- the run itself ---

    async def conduct(self, keyboard: Keyboard | None = None, on_key: Callable[[str], None] | None = None) -> int:
        """The whole run, from connecting to disconnecting; returns the exit code."""
        return await session.conduct(
            self._link, self, session.RUN, record=self._record, say=self._say, keyboard=keyboard, on_key=on_key
        )

    async def drive(self) -> None:
        """Everything on one connection."""
        c = self.controller
        tasks = []
        try:
            await c.unless_ended(c.look())
            self._ready = True
            if not c.start_attempted:
                problem = c.start_problem()
                self._say(f"Start is not possible now: {problem}." if problem else "Ready: the treadmill is at rest.")
            elif problem := c.unit_problem():
                self._say(f"The speed cannot be changed: {problem}. Stop (Space) works.")
            if c.state and c.state.code == fitshow.STOPPING:  # most likely from a Stop of an earlier run
                self._say(
                    f"{MAY_RESTART}, and it is sent if you press Space or Ctrl-C. "
                    "To leave without it, pull the power plug: the connection then drops, and Ctrl-C only "
                    "leaves the app."
                )
            tasks = [asyncio.create_task(work()) for work in (self._starting, self._sending)]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in tasks:
                if task.done():
                    task.result()  # raises what ended the run
        finally:
            for task in tasks:
                task.cancel()
            waiting, self._request = self._request, None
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
        self._count_from(now)
        self._say(
            f"WARNING: {speed} did not work after {TRIES} tries and is given up. The treadmill says it is set to "
            f"{now:.1f} km/h. The run goes on, and Stop works as before."
        )
