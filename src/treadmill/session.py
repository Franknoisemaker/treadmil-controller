"""What the belt tests and a run share: connect, drive, and never leave without Stop.

One lifecycle, so both give the same guarantees. Whatever happens after start was
sent (an error, a signal, a closed terminal), Stop goes out before the app ends. The one
exception: after a drop in a run nothing can be sent, so leaving while not connected sends no Stop.
"""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from treadmill import fitshow, ftms
from treadmill.control import (
    PULL_THE_PLUG,
    STANDSTILL_KEY,
    CannotStart,
    Controller,
    Link,
    RunEnded,
    StopResult,
)
from treadmill.recording import BackgroundRecorder, BackgroundWriter, Recorder, RecordingError

NEVER_STARTED = "This app never started the belt. If it is moving anyway, pull the power plug."
NEVER_ACTIVE = (
    "the treadmill never reported a countdown, a running state or a set speed above 0 after start, "
    "so this shows neither that start works nor that Stop does"
)
CHECK_THE_BELT = (
    "Check that the belt really stands still: the app cannot see it. If it moves, pull the power plug."
)
CLOSE_TIMEOUT = 5.0
SAVING_TIMEOUT = 1.0  # seconds after a run in the window; what is not written by then goes on being written
# Ctrl-C, a kill, a closing terminal, Ctrl-Z and Ctrl-\: none may leave the belt running.
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGTSTP, signal.SIGQUIT)
STOP_KEY = " "
CAFFEINATE = "/usr/bin/caffeinate"

Say = Callable[[str], None]
OnKey = Callable[[str | None, float], None]  # a key, or None at the end of input; and when it was pressed
# Reads keys until it is left, and calls `OnKey` from any thread. Its value: whether it can.
Keyboard = Callable[[OnKey], AbstractContextManager[bool]]


class CannotBegin(Exception):
    """The treadmill or the terminal lacks something, or the belt did not begin to run after start."""


@dataclass(frozen=True)
class Kind:
    """How a belt test and a run differ in how they end."""

    name: str
    is_test: bool  # it must show that the treadmill obeyed; for a run, the owner's Stop is the normal end


BELT_TEST = Kind("belt test", True)
RUN = Kind("run", False)


class TakesSignals(Protocol):
    def owner_stop(self, asked_at: float) -> None: ...

    def terminal_closed(self, at: float) -> None: ...


class Driver(TakesSignals, Protocol):
    """What the lifecycle talks to: it passes the owner's actions on to the current connection."""

    controller: Controller  # of the current connection, or of the last one that worked
    earlier_trouble: str  # with Stop, on connections before that one

    def stop(self, asked_at: float) -> None: ...

    def confirm_standstill(self, asked_at: float) -> None: ...

    def set_standstill_key(self, works: bool) -> None: ...

    async def drive(self) -> None: ...

    async def reconnected(self) -> bool:
        """After a connection ended: True once there is a new one, False when everything is over.

        Raises RunEnded when the owner leaves while there is no connection.
        """
        ...


class OneConnection:
    """For a belt test: whatever ends the connection ends the test."""

    earlier_trouble = ""

    def __init__(self, controller: Controller, drive: Callable[[], Awaitable[None]]) -> None:
        self.controller, self.drive = controller, drive
        self.stop = self.owner_stop = controller.owner_stop
        self.terminal_closed = controller.terminal_closed
        self.confirm_standstill = controller.confirm_standstill

    def set_standstill_key(self, works: bool) -> None:
        self.controller.has_standstill_key = works

    async def reconnected(self) -> bool:
        return False


# --- signals -----------------------------------------------------------------


@contextmanager
def stop_on_signals(target: TakesSignals) -> Iterator[None]:
    """Each of STOP_SIGNALS asks for Stop instead of ending or suspending the app."""
    if threading.current_thread() is not threading.main_thread():
        yield  # Python only delivers signals to the main thread
        return
    loop = asyncio.get_running_loop()

    def handler(signum: int, _frame: object) -> None:
        # Timed here, so a busy event loop shows up in the recorded delay.
        now = time.monotonic()
        if signum == signal.SIGHUP:
            loop.call_soon_threadsafe(target.terminal_closed, now)
        loop.call_soon_threadsafe(target.owner_stop, now)

    def drain() -> None:
        try:
            while waking.recv(4096):
                pass
        except BlockingIOError:
            pass

    # The handler only runs once the main thread does something. When another thread
    # received the signal, the event loop would sleep on; a byte in this socket wakes it.
    waking, woken_by = socket.socketpair()
    waking.setblocking(False)
    woken_by.setblocking(False)
    loop.add_reader(waking, drain)
    previous_fd = signal.set_wakeup_fd(woken_by.fileno(), warn_on_full_buffer=False)
    previous = {}
    try:
        for s in STOP_SIGNALS:
            previous[s] = signal.signal(s, handler)
        yield
    finally:
        for s, old in previous.items():
            signal.signal(s, old if old is not None else signal.SIG_DFL)
        signal.set_wakeup_fd(previous_fd)
        loop.remove_reader(waking)
        waking.close()
        woken_by.close()


# --- staying awake -----------------------------------------------------------


@contextmanager
def keep_awake(say: Say) -> Iterator[None]:
    """The screen stays on and the Mac awake meanwhile.

    On a dark or locked screen the first press of Stop could be lost, and a sleeping Mac could not send it.
    """
    problem = "could not keep the screen on and the Mac awake"
    advice = (
        "The screen may go dark during the run, and the first press of Stop may then be lost: it may only wake "
        "the screen. The Mac may also go to sleep, and then it cannot send Stop. Keep the screen on yourself."
    )
    try:
        awake = subprocess.Popen(
            # Display and system, until this process ends, however it does.
            [CAFFEINATE, "-d", "-i", "-w", str(os.getpid())],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,  # else Ctrl-C would end it before Stop is confirmed
        )
    except OSError as e:
        say(f"WARNING: {problem}: {e}. {advice}")
        yield
        return

    def check() -> None:
        if awake.poll() is not None:
            say(f"WARNING: {problem}: {CAFFEINATE} ended with code {awake.returncode}. {advice}")

    checking = asyncio.get_running_loop().call_later(1.0, check)
    try:
        yield
    finally:
        checking.cancel()
        awake.terminate()
        try:
            awake.wait(1.0)
        except subprocess.TimeoutExpired:
            awake.kill()


# --- the lifecycle -----------------------------------------------------------


def describe(e: BaseException) -> str:
    """Some errors, such as bleak's timeout, have no message."""
    return f"{type(e).__name__}: {e}" if str(e) else type(e).__name__


async def connect(link: Link, controller: Controller, say: Say) -> None:
    """Connect, check the channels and subscribe. Sends nothing."""
    try:
        await link.connect(controller.on_drop)
    except Exception as e:
        raise CannotBegin(f"could not connect: {describe(e)}") from e
    found, missing = ftms.find_channels(link.services)
    if fitshow.find_channels(link.services) is None:
        missing.append(f"the FitShow channels {fitshow.WRITE} and {fitshow.NOTIFY} in service {fitshow.SERVICE}")
    if missing:
        raise CannotBegin(f"this device is missing what the app needs: {', '.join(missing)}")
    for channel in (fitshow.NOTIFY, ftms.DATA, ftms.TRAINING_STATUS, ftms.MACHINE_STATUS):
        required = channel in (fitshow.NOTIFY, ftms.DATA)
        if not required and channel not in found:
            say(f"This device has no {channel}; its state may stay unknown.")
            continue
        try:
            await link.subscribe(channel, lambda data, channel=channel: controller.on_data(channel, data))
        except Exception as e:
            problem = f"could not subscribe to {channel}: {describe(e)}"
            if required:
                raise CannotBegin(problem) from e
            say(f"Going on without it: {problem}")
    controller.connection_works()


async def close(link: Link, say: Say) -> None:
    closing = asyncio.ensure_future(link.close())
    await asyncio.wait({closing}, timeout=CLOSE_TIMEOUT)
    if not closing.done():
        closing.cancel()
        say("Disconnecting took too long; gave up on it.")
    elif not closing.cancelled() and (e := closing.exception()):
        say(f"Disconnecting failed: {describe(e)}")


@contextmanager
def _keys(driver: Driver, keyboard: Keyboard | None, on_key: Callable[[str], None] | None) -> Iterator[None]:
    """Stop and "the belt stands still" by key; `on_key`, if any, gets the others."""
    if keyboard is None:
        yield
        return
    loop = asyncio.get_running_loop()

    def pressed(key: str | None, at: float) -> None:
        if key == STOP_KEY:
            driver.stop(at)
        elif key is None:
            driver.terminal_closed(at)
            if not driver.controller.has_ended:  # a closing terminal also sends SIGHUP; that is not a second wish
                driver.owner_stop(at)
        elif key == STANDSTILL_KEY:
            driver.confirm_standstill(at)
        elif on_key:
            on_key(key)

    def from_any_thread(key: str | None, at: float) -> None:
        try:
            loop.call_soon_threadsafe(pressed, key, at)
        except RuntimeError:
            pass  # the loop is closed, so everything is over

    with keyboard(from_any_thread) as works:
        if not works and on_key:
            raise CannotBegin("the app cannot read single keys from this terminal")
        driver.set_standstill_key(works)
        try:
            yield
        finally:
            driver.set_standstill_key(False)


async def conduct(
    link: Link,
    driver: Driver,
    kind: Kind,
    *,
    record: Callable[..., None],
    say: Say,
    keyboard: Keyboard | None = None,
    on_key: Callable[[str], None] | None = None,
) -> int:
    """Connect, drive, stop, report and disconnect; returns the exit code.

    Every connection ends with `finish`, which sends Stop if this run may have started the belt.
    Except after a drop in a run: nothing can be sent then, so leaving while not connected sends no Stop.
    """
    problem: str | None = "the app failed"
    code = 1

    async def first() -> None:
        await driver.controller.unless_ended(connect(link, driver.controller, say))
        await driver.drive()

    with stop_on_signals(driver), keep_awake(say):
        try:
            # The keys work until Stop is over: the owner may have to confirm a standstill.
            with _keys(driver, keyboard, on_key):
                problem = await _on_one_connection(driver.controller, first)
                while await driver.reconnected():
                    problem = await _on_one_connection(driver.controller, driver.drive)
        except (CannotBegin, RunEnded) as e:  # no keyboard, so not connected yet; or left while not connected
            problem = str(e)
        except asyncio.CancelledError:
            problem = "the app was cancelled"
            raise
        except Exception as e:
            problem = describe(e)
        finally:
            controller = driver.controller
            trouble = driver.earlier_trouble or controller.stop_trouble
            stop = controller.stop_result
            code = _report(controller, kind, problem, stop, trouble, say)
            await close(link, say)
            controller.closed = True  # a link that would not close may still send
            record(
                "end",
                outcome=problem or _outcome(controller, stop, trouble),
                stop="not sent" if stop is None else stop.detail,
                stop_confirmed=bool(stop and stop.confirmed),
                stop_confirmed_by=_confirmed_by(controller, stop),
                exit=code,
                stop_trouble=trouble or None,
                unit=controller.unit.name if controller.unit else None,
                fitshow_state=str(controller.state) if controller.state else None,
                named_state=controller.named_state,
                **controller.monitor.readings(),
            )
    return code


async def _on_one_connection(controller: Controller, work: Callable[[], Awaitable[None]]) -> str | None:
    """Do `work` and end the connection's controller; returns what went wrong."""
    try:
        await work()
        return None
    except (RunEnded, CannotBegin, CannotStart) as e:
        return str(e)
    except Exception as e:
        return describe(e)
    finally:
        await controller.finish()


def _confirmed_by(controller: Controller, stop: StopResult | None) -> str | None:
    if controller.standstill_confirmed:
        return "owner"
    return "treadmill" if stop and stop.confirmed else None


def _outcome(controller: Controller, stop: StopResult | None, trouble: str) -> str:
    """How a test that ran to its end went."""
    if trouble or not (stop and stop.confirmed):
        return trouble or "Stop was not confirmed"
    return "completed" if controller.was_active else NEVER_ACTIVE


def _report(
    controller: Controller, kind: Kind, problem: str | None, stop: StopResult | None, trouble: str, say: Say
) -> int:
    normal_end = problem is None or (controller.stopped_by_owner and not kind.is_test)
    if not normal_end:
        say(f"The {kind.name} ended early: {problem}.")
    if stop is None:
        say(PULL_THE_PLUG if controller.started_in_this_run else NEVER_STARTED)
        return 1
    if controller.standstill_confirmed:
        say(f"{stop.detail}.")
        say("If the belt moves after all, pull the power plug.")
        return 1
    if not stop.confirmed:
        say(f"{stop.detail}.")
        say(PULL_THE_PLUG)
        return 1
    say(f"Stopped: {stop.detail}.")
    say(CHECK_THE_BELT)
    if trouble:
        say(f"But this counts as a failure: {trouble}.")
        return 1
    if normal_end:
        if kind.is_test and not controller.was_active:
            say(f"But this counts as a failure: {NEVER_ACTIVE}.")
            return 1
        say(f"The {kind.name} is complete.")
    return 0 if normal_end or controller.stopped_by_owner else 1


# --- recording and output ----------------------------------------------------


def launch(
    main: Callable[[Callable[..., None], Say], Awaitable[int]],
    *,
    simulated: bool,
    recordings: Path,
    printer: Callable[[], BackgroundWriter],
    intro: list[str],
    about: dict[str, object],
    prefix: str = "belt-test",
    background: Callable[..., BackgroundRecorder] | None = None,
) -> int:
    """Run `main(record, say)` with its recording and output; returns the exit code.

    Without a recording there is no run, unless it is made by `background`, for the window: then the run
    goes on whatever becomes of it, and whoever passed `background` asks it what is wrong and tells the owner.
    """
    try:
        recorder = (background or Recorder)(recordings, simulated, prefix=prefix, **about)
    except RecordingError as e:
        print(e)
        return 1
    # Printed from another thread: a paused terminal must not hold up Stop.
    output = printer()
    say = output.put
    simulate = about.get("simulate")
    if simulated:
        which = f" ({simulate})" if simulate else ""
        say(f"SIMULATED treadmill{which}: no Bluetooth, nothing will move.")
    else:
        say("REAL treadmill: the belt will move.")
    for line in intro:
        say(line)
    code = 1

    async def run() -> None:
        nonlocal code
        code = await main(recorder.write, say)

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass  # outside the window where signals mean Stop: nothing was running
    finally:
        path = warning = None
        try:
            if isinstance(recorder, BackgroundRecorder):
                recorder.file.close(SAVING_TIMEOUT)
                path = recorder.file.path
            else:
                path = recorder.path
                error = recorder.close()
                warning = f"The recording is INCOMPLETE: {error}" if error else None
        except KeyboardInterrupt:
            warning = "The recording may be incomplete: Ctrl-C interrupted saving it."
        if path:
            say(f"Recording: {path}")
        if warning:
            say(warning)
            code = 1
        try:
            output.close()
        except KeyboardInterrupt:
            pass
    return code
