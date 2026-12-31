"""The belt test: start, set a speed, hold it, stop.

The longer test asks for several speeds, then pauses and resumes. One flow for
the simulated and the real treadmill; only the `Link` differs.
"""

from __future__ import annotations

import asyncio
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from treadmill import fitshow, ftms
from treadmill.control import PULL_THE_PLUG, CannotStart, Controller, Link, RunEnded, StopResult
from treadmill.recording import BackgroundWriter, Recorder, RecordingError

NEVER_STARTED = "This app never started the belt. If it is moving anyway, pull the power plug."
NEVER_ACTIVE = (
    "the treadmill never reported a countdown, a running state or a set speed above 0 after start, "
    "so this shows neither that start works nor that Stop does"
)
CHECK_THE_BELT = (
    "Check that the belt really stands still: the app cannot see it. If it moves, pull the power plug."
)
CLOSE_TIMEOUT = 5.0
LONG_SPEED, LONG_SLOWER_SPEED = 2.0, 1.5  # km/h
LONG_HOLD = 15.0  # seconds; a start countdown should be over by then
# Ctrl-C, a kill, a closing terminal, Ctrl-Z and Ctrl-\: none may leave the belt running.
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGTSTP, signal.SIGQUIT)


class CannotTest(Exception):
    """The test cannot begin; nothing was sent."""


@contextmanager
def _stop_on_signals(controller: Controller) -> Iterator[None]:
    """Each of STOP_SIGNALS asks for Stop instead of ending or suspending the app."""
    if threading.current_thread() is not threading.main_thread():
        yield  # Python only delivers signals to the main thread
        return
    loop = asyncio.get_running_loop()

    def handler(_signum: int, _frame: object) -> None:
        # Timed here, so a busy event loop shows up in the recorded delay.
        loop.call_soon_threadsafe(controller.owner_stop, time.monotonic())

    previous = {}
    try:
        for s in STOP_SIGNALS:
            previous[s] = signal.signal(s, handler)
        yield
    finally:
        for s, old in previous.items():
            signal.signal(s, old if old is not None else signal.SIG_DFL)


async def _prepare(link: Link, controller: Controller, say: Callable[[str], None]) -> None:
    """Connect, check the channels, subscribe and ask what must be known. Sends no command."""
    try:
        await link.connect(controller.on_drop)
    except Exception as e:
        raise CannotTest(f"could not connect: {type(e).__name__}: {e}") from e
    found, missing = ftms.find_channels(link.services)
    if fitshow.find_channels(link.services) is None:
        missing.append(f"the FitShow channels {fitshow.WRITE} and {fitshow.NOTIFY} in service {fitshow.SERVICE}")
    if missing:
        raise CannotTest(f"this device is missing what the test needs: {', '.join(missing)}")
    for channel in (fitshow.NOTIFY, ftms.DATA, ftms.TRAINING_STATUS, ftms.MACHINE_STATUS):
        required = channel in (fitshow.NOTIFY, ftms.DATA)
        if not required and channel not in found:
            say(f"This device has no {channel}; its state may stay unknown.")
            continue
        try:
            await link.subscribe(channel, lambda data, channel=channel: controller.on_data(channel, data))
        except Exception as e:
            problem = f"could not subscribe to {channel}: {type(e).__name__}: {e}"
            if required:
                raise CannotTest(problem) from e
            say(f"Going on without it: {problem}")
    await controller.learn()


async def _close(link: Link, say: Callable[[str], None]) -> None:
    closing = asyncio.ensure_future(link.close())
    await asyncio.wait({closing}, timeout=CLOSE_TIMEOUT)
    if not closing.done():
        closing.cancel()
        say("Disconnecting took too long; gave up on it.")
    elif not closing.cancelled() and (e := closing.exception()):
        say(f"Disconnecting failed: {type(e).__name__}: {e}")


class _Steps:
    """Announces the longer test's steps and marks each command with its step."""

    TOTAL = 7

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
    await controller.set_speed(speed)
    await _hold(controller, hold, say)


async def _long_test(controller: Controller, steps: _Steps, hold: float, say: Callable[[str], None]) -> None:
    """Everything up to Stop, whose step has begun when this returns."""
    fast, slower = LONG_SPEED, LONG_SLOWER_SPEED
    for title, command, held in (
        ("start", controller.start, False),
        (f"ask for {fast} km/h right after start", lambda: controller.set_speed(fast), True),
        (f"ask for {fast} km/h again", lambda: controller.set_speed(fast), True),
        (f"ask for {slower} km/h", lambda: controller.set_speed(slower), True),
        ("pause", controller.pause, True),
        ("resume", controller.resume, True),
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
    **timeouts: float,
) -> int:
    """Run the whole test and return the exit code. Every way out passes `finish`.

    The longer test has its own speeds, so it does not use `speed`.
    """
    steps = _Steps(record, say)
    controller = Controller(link, cap, record=steps.record if long else record, say=say, **timeouts)
    problem: str | None = "the app failed"
    code = 1
    with _stop_on_signals(controller):
        try:
            await controller.unless_ended(_prepare(link, controller, say))
            if long:
                await _long_test(controller, steps, hold, say)
            else:
                await _short_test(controller, speed, hold, say)
            controller.request_stop(reason="the test is complete")
            problem = None
        except (RunEnded, CannotTest, CannotStart) as e:
            problem = str(e)
        except Exception as e:
            problem = f"{type(e).__name__}: {e}"
        except asyncio.CancelledError:
            problem = "the app was cancelled"
            raise
        finally:
            try:
                await controller.finish()
            finally:
                stop = controller.stop_result
                code = _report(controller, problem, stop, say)
                await _close(link, say)
                controller.closed = True  # a link that would not close may still send
                record(
                    "end",
                    outcome=problem or _outcome(controller, stop),
                    stop="not sent" if stop is None else stop.detail,
                    stop_confirmed=bool(stop and stop.confirmed),
                    exit=code,
                    stop_trouble=controller.stop_trouble or None,
                    unit=controller.unit.name if controller.unit else None,
                    fitshow_state=str(controller.state) if controller.state else None,
                    **controller.monitor.readings(),
                )
    return code


def _outcome(controller: Controller, stop: StopResult | None) -> str:
    """How a test that ran to its end went."""
    if controller.stop_trouble or not (stop and stop.confirmed):
        return controller.stop_trouble or "Stop was not confirmed"
    return "completed" if controller.was_active else NEVER_ACTIVE


def _report(
    controller: Controller, problem: str | None, stop: StopResult | None, say: Callable[[str], None]
) -> int:
    if problem:
        say(f"The belt test ended early: {problem}.")
    if stop is None:
        say(PULL_THE_PLUG if controller.start_attempted else NEVER_STARTED)
        return 1
    if not stop.confirmed:
        say(f"{stop.detail}.")
        say(PULL_THE_PLUG)
        return 1
    say(f"Stopped: {stop.detail}.")
    say(CHECK_THE_BELT)
    if controller.stop_trouble:
        say(f"But this counts as a failure: {controller.stop_trouble}.")
        return 1
    if problem is None:
        if not controller.was_active:
            say(f"But this counts as a failure: {NEVER_ACTIVE}.")
            return 1
        say("The belt test is complete.")
    return 0 if problem is None or controller.stopped_by_owner else 1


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
    try:
        recorder = Recorder(recordings, link.simulated, **about, hold_s=hold, cap_kmh=cap)
    except RecordingError as e:
        print(e)
        return 1
    # Printed from another thread: a paused terminal must not hold up Stop.
    printer = BackgroundWriter(_print)
    say = printer.put
    if link.simulated:
        which = f" ({simulate})" if simulate else ""
        say(f"SIMULATED treadmill{which}: no Bluetooth, nothing will move.")
    else:
        say("REAL treadmill: the belt will move.")
    if long:
        highest = min(ftms.speed_units(LONG_SPEED), ftms.cap_units(cap)) / 100
        say(f"Longer test: up to {highest:g} km/h, cap {cap:g} km/h, hold {hold:g} s after each change.")
    else:
        say(f"Speed {speed:g} km/h, cap {cap:g} km/h, hold {hold:g} s.")
    code = 1

    async def main() -> None:
        nonlocal code
        code = await run_test(
            link, speed=speed, hold=hold, cap=cap, record=recorder.write, say=say, long=long, **timeouts
        )

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass  # outside the window where signals mean Stop: nothing was running
    finally:
        try:
            error = recorder.close()
            warning = f"The recording is INCOMPLETE: {error}" if error else None
        except KeyboardInterrupt:
            warning = "The recording may be incomplete: Ctrl-C interrupted saving it."
        say(f"Recording: {recorder.path}")
        if warning:
            say(warning)
            code = 1
        try:
            printer.close()
        except KeyboardInterrupt:
            pass
    return code
