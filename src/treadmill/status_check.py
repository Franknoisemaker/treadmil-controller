"""Does the treadmill answer on its FitShow channel, and in which speed unit?

Listens, asks for the status and then for the speed range, each up to three
times, and records everything. The link can send those two questions only, so
nothing here can start, stop or change the belt.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from treadmill import fitshow, ftms
from treadmill.gatt import Char, Service, short_uuid, subscribable_chars
from treadmill.recording import Recorder, RecordingError

BELT_MOVES = "THE BELT IS MOVING. PULL THE POWER PLUG NOW. This app cannot stop it."
TRIES = 3


class StatusLink(Protocol):
    """A treadmill, real or simulated, that can only be asked for its status and speed range."""

    simulated: bool
    services: list[Service]

    async def connect(self, on_drop: Callable[[], None]) -> None: ...

    async def subscribe(self, char: Char, on_data: Callable[[bytes], None]) -> None: ...

    async def ask_status(self) -> None: ...

    async def ask_range(self) -> None: ...

    async def close(self) -> None: ...


async def check(
    link: StatusLink,
    record: Callable[..., None],
    say: Callable[[str], None],
    *,
    listen: float = 3.0,  # seconds before the first question
    wait: float = 2.0,  # seconds for an answer to each question
    watch: float = 5.0,  # seconds to go on listening after the last one
) -> int:
    """Returns the exit code: 0 only when a state and a clear speed unit came back and the belt stayed still."""
    ended = asyncio.Event()  # the belt moves, or the connection is gone
    answered = asyncio.Event()  # with a status
    range_answered = asyncio.Event()  # with a range that can be read
    asked = moving = dropped = speed_known = False
    state = ""
    range_raw: bytes | None = None
    unit: fitshow.SpeedUnit | None = None

    def on_drop() -> None:
        nonlocal dropped
        dropped = True
        ended.set()

    def on_data(channel: str, data: bytes) -> None:
        nonlocal moving, speed_known, state, range_raw, unit
        record("notification", channel, data)
        if channel == ftms.DATA:
            frame = ftms.read_treadmill_data(data)
            if frame and frame.speed_kmh is not None:
                speed_known = True
                if frame.speed_kmh and not moving:
                    moving = True
                    say(BELT_MOVES)
                    ended.set()
            return
        status = fitshow.read_status(data) if channel == fitshow.NOTIFY else None
        say(f"   {channel}  {data.hex(' ')}" + (f"  (state: {status})" if status else ""))
        if status and asked:
            state = status
            answered.set()
        if channel == fitshow.NOTIFY and asked and fitshow.is_range(data):
            speeds = fitshow.read_range(data)
            if speeds or not range_answered.is_set():  # an unreadable one never replaces a readable one
                range_raw, unit = data, speeds.unit if speeds else None
            if speeds:
                range_answered.set()

    async def unless_ended(event: asyncio.Event | None, seconds: float) -> None:
        """Wait for `event`, the end of the check or the time, whichever is first."""
        waits = {asyncio.ensure_future(e.wait()) for e in (ended, event) if e}
        try:
            await asyncio.wait(waits, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for w in waits:
                w.cancel()

    outcome, code = "the check failed", 1
    try:
        await link.connect(on_drop)
        channels = fitshow.find_channels(link.services)
        if channels is None:
            outcome = "this device has no usable FitShow channel (fff1 and fff2 in fff0). Nothing was sent"
            return code
        await link.subscribe(channels[1], lambda data: on_data(fitshow.NOTIFY, data))
        for char in subscribable_chars([c for s in link.services for c in s.chars]):
            if char == channels[1]:
                continue
            channel = short_uuid(char.uuid)
            try:
                await link.subscribe(char, lambda data, channel=channel: on_data(channel, data))
            except Exception as e:
                say(f"Going on without {channel}: {type(e).__name__}: {e}")

        say(f"Listening for {listen:g} s before asking.")
        await unless_ended(None, listen)
        if not ended.is_set() and not speed_known:
            outcome = "the treadmill does not report its speed, so a moving belt would go unnoticed. Nothing was sent"
            return code
        for question, ask, came in (
            (fitshow.STATUS_QUESTION, link.ask_status, answered),
            (fitshow.RANGE_QUESTION, link.ask_range, range_answered),
        ):
            for n in range(1, TRIES + 1):
                if ended.is_set() or came.is_set():
                    break
                asked = True
                say(f"-> {fitshow.QUESTIONS[question]} ({question.hex(' ')}), try {n} of {TRIES}")
                record("question", fitshow.WRITE, question)
                await ask()
                await unless_ended(came, wait)
        if asked and not ended.is_set():
            shown = range_raw.hex(" ") if range_raw else "none"
            say(f"Speed range, raw answer: {shown}. Speed unit: {unit.name if unit else 'not known'}.")
            record("unit", fitshow.NOTIFY, range_raw, unit=unit.name if unit else "not known")
        if asked and not ended.is_set():
            say(f"Listening for {watch:g} more seconds.")
            await unless_ended(None, watch)

        if moving:
            outcome = "the belt moved" if asked else "the belt was already moving. Nothing was sent"
        elif dropped:
            outcome = "the connection was lost"
        elif answered.is_set() and unit:
            outcome, code = f"the FitShow channel answers. State: {state}. Speed unit: {unit.name}", 0
        elif answered.is_set():
            outcome = f"the FitShow channel answers. State: {state}. But the speed unit is not clear"
        else:
            outcome = "the FitShow channel did not answer with a status"
        return code
    except Exception as e:
        outcome = f"{type(e).__name__}: {e}"
        return code
    except asyncio.CancelledError:
        outcome = "ended by the owner"
        raise
    finally:
        say(f"Result: {outcome}.")
        unit_name = unit.name if unit else None
        record("end", outcome=outcome, answered=answered.is_set(), unit=unit_name, belt_moved=moving, exit=code)
        try:
            await asyncio.wait_for(link.close(), 5)
        except Exception as e:
            say(f"Disconnecting failed: {type(e).__name__}: {e}")


def run(link: StatusLink, recordings: Path, **times: float) -> int:
    try:
        recorder = Recorder(recordings, link.simulated, prefix="fitshow-status")
    except RecordingError as e:
        print(e)
        return 1

    def say(text: str) -> None:
        print(text, flush=True)

    if link.simulated:
        say("SIMULATED treadmill: no Bluetooth.")
    else:
        say("REAL treadmill: asking for its status and speed range only.")
    code = 1
    try:
        code = asyncio.run(check(link, recorder.write, say, **times))
    except KeyboardInterrupt:
        pass
    finally:
        error = recorder.close()
        say(f"Recording: {recorder.path}")
        if error:
            say(f"The recording is INCOMPLETE: {error}")
            code = 1
    return code
