"""The belt test: start, set a speed, hold it, stop.

The longer test asks for several speeds. One flow for the simulated and the real
treadmill; only the `Link` differs. `session` holds what a run shares with it.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from pathlib import Path

from treadmill import ftms, session, terminal
from treadmill.control import Controller, Link
from treadmill.recording import BackgroundWriter
from treadmill.session import CannotBegin, Keyboard

LONG_SPEED, LONG_SLOWER_SPEED = 2.4, 2.0  # km/h
LONG_HOLD = 15.0  # seconds; a start countdown should be over by then
RUNNING_TIMEOUT = 15.0  # seconds from start; the real treadmill needs about 3


class _Steps:
    """Announces the longer test's steps and marks each command with its step."""

    TOTAL = 5

    def __init__(self, controller_record: Callable[..., None], say: Callable[[str], None]) -> None:
        self._record, self._say = controller_record, say
        self._number = 0
        self._current = ""

    def begin(self, title: str) -> None:
        self._number += 1
        self._current = f"{self._number}: {title}"
        self._say(f"Step {self._number} of {self.TOTAL}: {title}")
        self._record("step", step=self._current)

    def record(self, kind: str, *args: object, **extra: object) -> None:
        if kind == "command":
            extra["step"] = self._current
        self._record(kind, *args, **extra)


async def _hold(controller: Controller, hold: float, say: Callable[[str], None]) -> None:
    say(f"Holding for {hold:g} s; press Ctrl-C to stop.")
    await controller.unless_ended(asyncio.sleep(hold))


async def _short_test(controller: Controller, speed: float, hold: float, say: Callable[[str], None]) -> None:
    await controller.start()
    say("Waiting until the treadmill reports running: it drops a speed sent before that.")
    if not await controller.wait_for(lambda: controller.is_running, RUNNING_TIMEOUT):
        raise CannotBegin(f"the treadmill did not report running within {RUNNING_TIMEOUT:g} s after start")
    await controller.set_speed(speed)
    await _hold(controller, hold, say)


async def _long_test(controller: Controller, steps: _Steps, hold: float, say: Callable[[str], None]) -> None:
    """Everything up to Stop, whose step has begun when this returns."""
    fast, slower = LONG_SPEED, LONG_SLOWER_SPEED
    for title, command, held in (
        ("start", controller.start, False),
        # On purpose without waiting: it shows what the treadmill does with an early speed.
        (f"ask for {fast} km/h right after start", lambda: controller.set_speed(fast), True),
        (f"ask for {fast} km/h again", lambda: controller.set_speed(fast), True),
        (f"ask for {slower} km/h", lambda: controller.set_speed(slower), True),
    ):
        controller.check_running()
        steps.begin(title)
        await command()
        if held:
            await _hold(controller, hold, say)
    steps.begin("stop")


async def run_test(
    link: Link,
    *,
    speed: float,
    hold: float,
    cap: float,
    record: Callable[..., None],
    say: Callable[[str], None],
    long: bool = False,
    keyboard: Keyboard | None = None,
    **timeouts: float,
) -> int:
    """Run the whole test and return the exit code.

    The longer test has its own speeds, so it does not use `speed`.
    """
    steps = _Steps(record, say)
    controller = Controller(link, cap, record=steps.record if long else record, say=say, **timeouts)

    async def drive() -> None:
        await controller.unless_ended(controller.learn())
        if long:
            await _long_test(controller, steps, hold, say)
        else:
            await _short_test(controller, speed, hold, say)
        controller.request_stop(reason="the test is complete")

    return await session.conduct(
        link, session.OneConnection(controller, drive), session.BELT_TEST, record=record, say=say, keyboard=keyboard
    )


def _print(text: str) -> None:
    try:
        print(text, flush=True)
    except Exception:
        print(text, file=sys.stderr, flush=True)


def run(
    link: Link,
    *,
    speed: float,
    hold: float,
    cap: float,
    recordings: Path,
    long: bool = False,
    simulate: str | None = None,
    **timeouts: float,
) -> int:
    """Run the test with its recording and output; returns the exit code.

    `simulate` names the simulated treadmill's behaviour, when one was picked.
    """
    about: dict[str, object] = {"test": "long"} if long else {"speed_kmh": speed}
    if simulate:
        about["simulate"] = simulate
    if long:
        highest = min(ftms.speed_units(LONG_SPEED), ftms.cap_units(cap)) / 100
        intro = f"Longer test: up to {highest:g} km/h, cap {cap:g} km/h, hold {hold:g} s after each change."
    else:
        intro = f"Speed {speed:g} km/h, cap {cap:g} km/h, hold {hold:g} s."

    def main(record: Callable[..., None], say: Callable[[str], None]):
        return run_test(
            link, speed=speed, hold=hold, cap=cap, record=record, say=say, long=long,
            keyboard=terminal.Keyboard if terminal.can_read_keys() else None, **timeouts,
        )

    return session.launch(
        main, simulated=link.simulated, recordings=recordings, printer=lambda: BackgroundWriter(_print),
        intro=[intro], about={**about, "hold_s": hold, "cap_kmh": cap},
    )
