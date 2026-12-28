"""The belt test: take control, start, set a speed, hold it, stop.

One flow for the simulated and the real treadmill; only the `Link` differs.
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

from treadmill import ftms
from treadmill.control import Controller, Link, RunEnded, StopResult
from treadmill.recording import BackgroundWriter, Recorder, RecordingError

PULL_THE_PLUG = "PULL THE POWER PLUG NOW. The app cannot confirm that the belt has stopped."
NEVER_STARTED = "This app never started the belt. If it is moving anyway, pull the power plug."
CLOSE_TIMEOUT = 5.0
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
    """Connect, check the channels and subscribe. Sends no command."""
    try:
        await link.connect(controller.on_drop)
    except Exception as e:
        raise CannotTest(f"could not connect: {type(e).__name__}: {e}") from e
    found, missing = ftms.find_channels(link.services)
    if missing:
        raise CannotTest(f"this device is missing what the test needs: {', '.join(missing)}")
    for channel in (ftms.CONTROL, ftms.DATA, ftms.TRAINING_STATUS, ftms.MACHINE_STATUS):
        required = channel in (ftms.CONTROL, ftms.DATA)
        if channel not in found:
            say(f"This device has no {channel}; its state may stay unknown.")
            continue
        try:
            await link.subscribe(channel, lambda data, channel=channel: controller.on_data(channel, data))
        except Exception as e:
            problem = f"could not subscribe to {channel}: {type(e).__name__}: {e}"
            if required:
                raise CannotTest(problem) from e
            say(f"Going on without it: {problem}")


async def _close(link: Link, say: Callable[[str], None]) -> None:
    closing = asyncio.ensure_future(link.close())
    await asyncio.wait({closing}, timeout=CLOSE_TIMEOUT)
    if not closing.done():
        closing.cancel()
        say("Disconnecting took too long; gave up on it.")
    elif not closing.cancelled() and (e := closing.exception()):
        say(f"Disconnecting failed: {type(e).__name__}: {e}")


async def run_test(
    link: Link,
    *,
    speed: float,
    hold: float,
    cap: float,
    record: Callable[..., None],
    say: Callable[[str], None],
    **timeouts: float,
) -> int:
    """Run the whole test and return the exit code. Every way out passes `finish`."""
    controller = Controller(link, cap, record=record, say=say, **timeouts)
    problem: str | None = "the app failed"
    code = 1
    with _stop_on_signals(controller):
        try:
            await controller.unless_ended(_prepare(link, controller, say))
            await controller.take_control()
            await controller.start()
            await controller.set_speed(speed)
            say(f"Holding for {hold:g} s; press Ctrl-C to stop.")
            await controller.unless_ended(asyncio.sleep(hold))
            controller.request_stop(reason="the test is complete")
            problem = None
        except (RunEnded, CannotTest) as e:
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
                    outcome=problem or ("completed" if code == 0 else "Stop was not confirmed"),
                    stop="not sent" if stop is None else stop.detail,
                    stop_confirmed=bool(stop and stop.confirmed),
                    exit=code,
                    **controller.monitor.readings(),
                )
    return code


def _report(
    controller: Controller, problem: str | None, stop: StopResult | None, say: Callable[[str], None]
) -> int:
    if problem:
        say(f"The belt test ended early: {problem}.")
    if stop is None:
        say("No Stop was needed: the belt was never started." if not controller.start_attempted else PULL_THE_PLUG)
        return 1
    if not stop.confirmed:
        say(f"{stop.detail}.")
        say(PULL_THE_PLUG if controller.start_attempted else NEVER_STARTED)
        return 1
    say(f"Stopped: {stop.detail}.")
    if problem is None:
        say("The belt test is complete.")
    return 0 if problem is None or controller.stopped_by_owner else 1


def _print(text: str) -> None:
    try:
        print(text, flush=True)
    except Exception:
        print(text, file=sys.stderr, flush=True)


def run(link: Link, *, speed: float, hold: float, cap: float, recordings: Path, **timeouts: float) -> int:
    """Run the test with its recording and output; returns the exit code."""
    try:
        recorder = Recorder(recordings, link.simulated, speed_kmh=speed, hold_s=hold, cap_kmh=cap)
    except RecordingError as e:
        print(e)
        return 1
    # Printed from another thread: a paused terminal must not hold up Stop.
    printer = BackgroundWriter(_print)
    say = printer.put
    if link.simulated:
        say("SIMULATED treadmill: no Bluetooth, nothing will move.")
    else:
        say("REAL treadmill: the belt will move.")
    say(f"Speed {speed:g} km/h, cap {cap:g} km/h, hold {hold:g} s.")
    code = 1

    async def main() -> None:
        nonlocal code
        code = await run_test(link, speed=speed, hold=hold, cap=cap, record=recorder.write, say=say, **timeouts)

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
