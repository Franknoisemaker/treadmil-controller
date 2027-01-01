"""A run at the terminal: single keys in, messages and a status line out."""

from __future__ import annotations

import math
import os
import select
import shutil
import sys
import termios
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from treadmill import session
from treadmill.control import STANDSTILL_KEY, Link
from treadmill.recording import BackgroundWriter
from treadmill.run import Readings, Run
from treadmill.session import STOP_KEY, OnKey

START_KEY, FASTER_KEY, SLOWER_KEY, RECONNECT_KEY = "s", "u", "d", "r"
KEYS = f"{START_KEY} start, {FASTER_KEY} faster, {SLOWER_KEY} slower, Space STOP"
_OTHER_KEYS = f"{FASTER_KEY} faster {SLOWER_KEY} slower {START_KEY} start"  # may be cut at the end
_LETTERS = {START_KEY, FASTER_KEY, SLOWER_KEY, STANDSTILL_KEY, RECONNECT_KEY}
_NO_BREAK_SPACE = b"\xc2\xa0"  # Option+Space on a Mac


# --- keys --------------------------------------------------------------------


class KeyParser:
    """Turns what the terminal sends into keys; whole escape sequences count as nothing.

    A space is always a key, wherever it stands: it means Stop.
    """

    ESC, BEL = 0x1B, 0x07
    ALT_WITHIN = 0.1  # seconds; a byte that follows Esc later is a key of its own
    REST_WITHIN = 1.0  # the rest of a sequence that has clearly begun
    REPEAT_WITHIN = 0.15  # the same letter again so soon: the key is held down, not pressed again

    def __init__(self) -> None:
        self._inside = ""  # "", "esc", "csi", "ss3" or "string"
        self._last_at = 0.0
        self._letter_at: dict[str, float] = {}  # when each letter came last, repeats included

    def feed(self, data: bytes, at: float) -> list[str]:
        limit = self.ALT_WITHIN if self._inside == "esc" else self.REST_WITHIN
        if at - self._last_at > limit:
            self._inside = ""
        self._last_at = at
        if STOP_KEY.encode() in data or _NO_BREAK_SPACE in data:
            self._inside = ""
            return [STOP_KEY]  # Stop overtakes the other keys that came with it
        keys = []
        for byte in data:
            if self._inside:
                self._inside = self._next(byte)
            elif byte == self.ESC:
                self._inside = "esc"
            elif (key := chr(byte).lower()) in _LETTERS:
                if at - self._letter_at.get(key, -math.inf) >= self.REPEAT_WITHIN:
                    keys.append(key)
                self._letter_at[key] = at
        return keys

    def _next(self, byte: int) -> str:
        """Where a byte inside an escape sequence leads."""
        if byte == self.ESC:
            return "esc"  # a new one, or the end of a string
        if self._inside == "esc":
            return {ord("["): "csi", ord("O"): "ss3", **dict.fromkeys(b"]P_^X", "string")}.get(byte, "")
        if self._inside == "csi":
            return "" if 0x40 <= byte <= 0x7E else "csi"
        if self._inside == "string":
            return "" if byte == self.BEL else "string"
        return ""  # ss3 has one more byte


def can_read_keys() -> bool:
    try:
        return sys.stdin.isatty() and os.isatty(sys.stdin.fileno())
    except (OSError, ValueError, AttributeError):
        return False


class Keyboard:
    """Reads single keys from the terminal, without Enter, until it is left.

    Keys are read and timed on a thread of their own, so a busy app does not make
    them look later than they were.
    """

    def __init__(self, on_key: OnKey, fd: int | None = None) -> None:
        self._on_key = on_key
        self._fd = sys.stdin.fileno() if fd is None else fd
        self._before: list | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> bool:
        """Whether keys can be read."""
        pipe: tuple[int, ...] = ()
        try:
            before = termios.tcgetattr(self._fd)
            mode = termios.tcgetattr(self._fd)
            # Ctrl-S must not pause the output, and no other Ctrl key may do more than send a
            # signal. ISIG stays on: Ctrl-C is a signal, which works even if this thread does not.
            mode[0] &= ~termios.IXON
            mode[3] &= ~(termios.ICANON | termios.ECHO | termios.IEXTEN)
            mode[6][termios.VMIN], mode[6][termios.VTIME] = 1, 0
            self._before = before
            # TCSANOW: the other ways wait for the output, which may be paused.
            termios.tcsetattr(self._fd, termios.TCSANOW, mode)
            termios.tcflush(self._fd, termios.TCIFLUSH)  # typed before anybody could know what it does
            pipe = self._wake_r, self._wake_w = os.pipe()
            thread = threading.Thread(target=self._read, daemon=True)
            thread.start()
        except (termios.error, OSError, RuntimeError):  # the last: no thread can be started
            for fd in pipe:
                os.close(fd)
            self._restore()
            return False
        self._thread = thread
        return True

    def __exit__(self, *_exc: object) -> None:
        if self._thread:
            os.write(self._wake_w, b"x")
            self._thread.join(1.0)
            if not self._thread.is_alive():
                os.close(self._wake_r)
                os.close(self._wake_w)
        self._restore()

    def _restore(self) -> None:
        if self._before is None:
            return
        for step in (
            lambda: termios.tcflush(self._fd, termios.TCIFLUSH),  # not for the shell
            lambda: termios.tcsetattr(self._fd, termios.TCSANOW, self._before),
        ):
            try:
                step()
            except (termios.error, OSError):
                pass  # the terminal is gone

    def _read(self) -> None:
        parser = KeyParser()
        while True:
            try:
                ready, _, _ = select.select([self._fd, self._wake_r], [], [])
                at = time.monotonic()
                if self._wake_r in ready:
                    return
                data = os.read(self._fd, 1024)
            except (OSError, ValueError):
                at, data = time.monotonic(), b""
            if not data:
                self._on_key(None, at)
                return
            for key in parser.feed(data, at):
                self._on_key(key, at)


# --- output ------------------------------------------------------------------


@dataclass(frozen=True)
class Status:
    """The line that stays at the bottom; empty: none."""

    text: str


class Screen:
    """Prints messages above a status line. Used on one thread only, the writer's."""

    CLEAR = "\r\x1b[K"

    def __init__(self) -> None:
        self._status = ""

    def write(self, item: str | Status) -> None:
        if isinstance(item, Status):
            if item.text == self._status:
                return
            self._status = item.text
            text = ""
        else:
            text = f"{item}\n"
        # Cut to one line: a longer one could not be cleared again.
        width = shutil.get_terminal_size().columns - 1
        print(f"{self.CLEAR}{text}{self._status[:width]}", end="", flush=True)


def status_line(r: Readings) -> str:
    """What matters most comes first, because the line is cut at the window's width."""
    parts = [r.state]
    parts.append("no speed yet" if r.set_kmh is None else f"set to {r.set_kmh:.1f} km/h")
    if r.elapsed_s is not None:
        parts.append(f"{r.elapsed_s // 60}:{r.elapsed_s % 60:02}")
    if r.distance_m is not None:
        parts.append(f"{r.distance_m} m")
    if r.waiting_kmh is not None:
        parts.append(f"{r.waiting_kmh:.1f} waits")
    if r.lost:
        how = "reconnecting ..." if r.reconnecting else f"{RECONNECT_KEY} reconnect"
        return " | ".join(["NOT CONNECTED", how, "Ctrl-C leave", f"OLD: {parts[0]}", *parts[1:]])
    if r.silent:
        parts = ["NO DATA", f"OLD: {parts[0]}", *parts[1:]]
    if r.can_confirm:
        return " | ".join([f"{STANDSTILL_KEY} = the belt stands still", *parts])
    return " | ".join(["Space STOP", *parts, _OTHER_KEYS])


# --- the run -----------------------------------------------------------------


def run(link: Link, *, cap: float, recordings: Path, simulate: str | None = None, **timeouts: float) -> int:
    """A whole run at this terminal; returns the exit code."""

    async def main(record: Callable[..., None], say: Callable[[object], None]) -> int:
        def show() -> None:
            say(Status(status_line(the_run.readings())))

        the_run = Run(link, cap, record=record, say=say, on_change=show, **timeouts)
        actions = {START_KEY: the_run.start, FASTER_KEY: the_run.faster, SLOWER_KEY: the_run.slower,
                   RECONNECT_KEY: the_run.reconnect}

        def on_key(key: str) -> None:
            actions[key]()
            show()

        try:
            return await the_run.conduct(Keyboard, on_key)
        finally:
            the_run.on_change = lambda: None
            say(Status(""))

    return session.launch(
        main, simulated=link.simulated, recordings=recordings, printer=lambda: BackgroundWriter(Screen().write),
        prefix="run",
        intro=[
            f"Keys: {KEYS}. Ctrl-C stops too. Stop ends the run.",
            f"Each {FASTER_KEY} or {SLOWER_KEY} changes the speed by 0.2 km/h, from 1.6 up to the cap of {cap:g} km/h.",
            f"If the connection drops: {RECONNECT_KEY} reconnects, Ctrl-C leaves. Meanwhile the app cannot stop the belt.",
            "The speed shown is the one the treadmill is set to, not what the belt does.",
        ],
        about={"command": "run", "cap_kmh": cap, **({"simulate": simulate} if simulate else {})},
    )
