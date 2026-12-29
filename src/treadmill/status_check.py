"""Does the treadmill answer on its FitShow channel?

Listens, asks for the status up to three times and records everything. The link
can send that one question only, so nothing here can start, stop or change the belt.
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
    """A treadmill, real or simulated, that can only be asked for its status."""

    simulated: bool
    services: list[Service]

    async def connect(self, on_drop: Callable[[], None]) -> None: ...

    async def subscribe(self, char: Char, on_data: Callable[[bytes], None]) -> None: ...

    async def ask_status(self) -> None: ...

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
    """Returns the exit code: 0 only when the treadmill answered and the belt stayed still."""
    ended = asyncio.Event()  # the belt moves, or the connection is gone
    answered = asyncio.Event()
    asked = moving = dropped = speed_known = False
    state = ""

    def on_drop() -> None:
        nonlocal dropped
        dropped = True
        ended.set()

    def on_data(channel: str, data: bytes) -> None:
        nonlocal moving, speed_known, state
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
        for n in range(1, TRIES + 1):
            if ended.is_set() or answered.is_set():
                break
            asked = True
            say(f"-> what is your status? ({fitshow.STATUS_QUESTION.hex(' ')}), try {n} of {TRIES}")
            record("question", fitshow.WRITE, fitshow.STATUS_QUESTION)
            await link.ask_status()
            await unless_ended(answered, wait)
        if asked and not ended.is_set():
            say(f"Listening for {watch:g} more seconds.")
            await unless_ended(None, watch)

        if moving:
            outcome = "the belt moved" if asked else "the belt was already moving. Nothing was sent"
        elif dropped:
            outcome = "the connection was lost"
        elif answered.is_set():
            outcome, code = f"the FitShow channel answers. State: {state}", 0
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
        record("end", outcome=outcome, answered=answered.is_set(), belt_moved=moving, exit=code)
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

    say("SIMULATED treadmill: no Bluetooth." if link.simulated else "REAL treadmill: asking for its status only.")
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
