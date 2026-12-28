"""The treadmill's Fitness Machine Service: command bytes and frame reading.

Pure protocol code: bytes in, bytes and readings out, no Bluetooth. Every value
comes from ftms-bytes.md in the "Drive the treadmill" epic, which also says how
far each one can be trusted. Numbers are little-endian; speeds are 0.01 km/h.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from treadmill.gatt import Char, Service, short_uuid

SERVICE = "1826"
CONTROL = "2ad9"  # commands are written here; answers come back as indications
DATA = "2acd"  # speed, distance, time, about once a second
TRAINING_STATUS = "2ad3"
MACHINE_STATUS = "2ada"

TAKE_CONTROL = b"\x00"
START = b"\x07"
STOP = b"\x08\x01"
PAUSE = b"\x08\x02"
SET_SPEED = 0x02  # followed by the speed as uint16

MIN_KMH = 1.0
MAX_KMH = 10.0
MIN_UNITS = 100
STEP_UNITS = 10  # the treadmill moves in 0.1 km/h steps
UINT16_MAX = 0xFFFF

SUCCESS = 0x01
RESULTS = {
    SUCCESS: "accepted",
    0x02: "command not supported",
    0x03: "invalid parameter",
    0x04: "operation failed",
    0x05: "control not permitted",
}


class LimitError(ValueError):
    """A speed, cap or hold time that must not be used; the message says why."""


# --- numbers -----------------------------------------------------------------


def _number(value: object, what: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise LimitError(f"{what} must be a number, not {value!r}")
    if not isinstance(value, int) and not math.isfinite(value):
        raise LimitError(f"{what} must be a finite number, not {value}")
    # str() first: 2.3 as a float is 2.29999..., which would truncate to 229.
    return Decimal(str(value)) if isinstance(value, float) else Decimal(value)


def speed_units(kmh: float) -> int:
    """A requested speed in 0.01 km/h. Refuses below 1.0 km/h and off the 0.1 step.

    There is no upper limit here: the cap is enforced where commands are written.
    """
    units = _number(kmh, "The speed") * 100
    if units < MIN_UNITS:
        raise LimitError(f"The speed must be at least {MIN_KMH} km/h, not {kmh}")
    if units >= UINT16_MAX:
        return UINT16_MAX  # absurd, but still encodable, so it reaches the cap
    if units % STEP_UNITS:
        raise LimitError(f"The speed must be in steps of 0.1 km/h, not {kmh}")
    return int(units)


def cap_units(kmh: float) -> int:
    """The speed cap in 0.01 km/h, rounded down to a step the treadmill has."""
    units = _number(kmh, "The speed cap") * 100
    if not MIN_UNITS <= units <= int(MAX_KMH * 100):
        raise LimitError(f"The speed cap must be from {MIN_KMH} to {MAX_KMH} km/h, not {kmh}")
    return int(units) // STEP_UNITS * STEP_UNITS


def check_hold(seconds: float) -> float:
    if _number(seconds, "The hold time") < 0:
        raise LimitError(f"The hold time cannot be negative, not {seconds}")
    return float(seconds)


# --- commands ----------------------------------------------------------------


def target_speed(units: int) -> bytes:
    return bytes([SET_SPEED]) + units.to_bytes(2, "little")


def target_units(data: bytes) -> int | None:
    """The speed in a set-speed command, or None for anything else."""
    if len(data) == 3 and data[0] == SET_SPEED:
        return int.from_bytes(data[1:], "little")
    return None


def command_name(data: bytes) -> str | None:
    """What a command is called, or None when it is not one of the five allowed."""
    units = target_units(data)
    if units is not None:
        return f"set speed {units / 100:g} km/h"
    return {TAKE_CONTROL: "take control", START: "start", STOP: "stop", PAUSE: "pause"}.get(data)


@dataclass(frozen=True)
class Answer:
    code: int  # the first byte of the command being answered
    result: int

    @property
    def accepted(self) -> bool:
        return self.result == SUCCESS

    @property
    def meaning(self) -> str:
        return RESULTS.get(self.result, f"unknown result {self.result:02x}")


def read_answer(data: bytes) -> Answer | None:
    """`80`, the command code, the result; None for anything else."""
    if len(data) == 3 and data[0] == 0x80:
        return Answer(code=data[1], result=data[2])
    return None


# --- frames ------------------------------------------------------------------


@dataclass(frozen=True)
class TreadmillData:
    """One `2acd` frame; a field the frame does not carry is None."""

    speed_kmh: float | None = None
    distance_m: int | None = None
    elapsed_s: int | None = None


# (flag bit, bit value that means "present", size, field name) in frame order.
_DATA_FIELDS = (
    (0, 0, 2, "speed"),
    (2, 1, 3, "distance"),
    (7, 1, 5, "energy"),
    (8, 1, 1, "heart rate"),
    (10, 1, 2, "elapsed"),
)
_KNOWN_FLAGS = sum(1 << bit for bit, *_ in _DATA_FIELDS)


def read_treadmill_data(data: bytes) -> TreadmillData | None:
    """None unless every flag is a known one and the length is exactly right."""
    if len(data) < 2:
        return None
    flags = int.from_bytes(data[:2], "little")
    if flags & ~_KNOWN_FLAGS:
        return None
    values: dict[str, int] = {}
    at = 2
    for bit, present, size, name in _DATA_FIELDS:
        if flags >> bit & 1 == present:
            values[name] = int.from_bytes(data[at : at + size], "little")
            at += size
    if at != len(data):
        return None
    speed = values.get("speed")
    return TreadmillData(
        speed_kmh=None if speed is None else speed / 100,
        distance_m=values.get("distance"),
        elapsed_s=values.get("elapsed"),
    )


UNKNOWN = "unknown"
IDLE = "idle"
RUNNING = "running"
PRE_WORKOUT = "pre-workout"
STOPPED = "stopped"
PAUSED = "paused"
SAFETY_KEY = "stopped by the safety key"
CONTROL_LOST = "control lost"

_STATES = {
    (TRAINING_STATUS, b"\x00\x01"): IDLE,
    (TRAINING_STATUS, b"\x00\x0d"): RUNNING,
    (TRAINING_STATUS, b"\x00\x0e"): PRE_WORKOUT,
    (MACHINE_STATUS, b"\x02\x01"): STOPPED,
    (MACHINE_STATUS, b"\x02\x02"): PAUSED,
    (MACHINE_STATUS, b"\x03"): SAFETY_KEY,
    (MACHINE_STATUS, b"\x04"): RUNNING,
    (MACHINE_STATUS, b"\xff"): CONTROL_LOST,
}


class Monitor:
    """The latest speed, distance, time and named state the treadmill reported."""

    def __init__(self) -> None:
        self.speed_kmh: float | None = None
        self.distance_m: int | None = None
        self.elapsed_s: int | None = None
        self.state = UNKNOWN

    def feed(self, channel: str, data: bytes) -> str | None:
        """Take in one notification. Returns it in words, or None if not understood."""
        if channel == DATA:
            frame = read_treadmill_data(data)
            if frame is None:
                return None
            words = []
            if frame.speed_kmh is not None:
                self.speed_kmh = frame.speed_kmh
                words.append(f"{frame.speed_kmh:.2f} km/h")
            if frame.distance_m is not None:
                self.distance_m = frame.distance_m
                words.append(f"{frame.distance_m} m")
            if frame.elapsed_s is not None:
                self.elapsed_s = frame.elapsed_s
                words.append(f"{frame.elapsed_s} s")
            return ", ".join(words) or "no readings"
        state = _STATES.get((channel, data))
        if state is not None:
            self.state = state
            return f"state: {state}"
        if channel == MACHINE_STATUS and len(data) == 3 and data[0] == 0x05:
            return f"target speed is now {int.from_bytes(data[1:], 'little') / 100:g} km/h"
        return None

    def readings(self) -> dict[str, object]:
        return {
            "speed_kmh": self.speed_kmh,
            "distance_m": self.distance_m,
            "elapsed_s": self.elapsed_s,
            "state": self.state,
        }


# --- channels ----------------------------------------------------------------

_REQUIRED = {CONTROL: ("write", "indicate"), DATA: ("notify",)}
_OPTIONAL = {TRAINING_STATUS: ("notify",), MACHINE_STATUS: ("notify",)}


def find_channels(services: list[Service]) -> tuple[dict[str, Char], list[str]]:
    """The FTMS channels by short UUID, and what is missing for a belt test."""
    chars = [c for s in services if short_uuid(s.uuid) == SERVICE for c in s.chars]
    found: dict[str, Char] = {}
    missing = [] if any(short_uuid(s.uuid) == SERVICE for s in services) else [f"service {SERVICE}"]
    for channel, needs in {**_REQUIRED, **_OPTIONAL}.items():
        for c in chars:
            if short_uuid(c.uuid) == channel and set(needs) <= set(c.properties):
                found[channel] = c
                break
        else:
            if channel in _REQUIRED:
                missing.append(f"channel {channel} ({' + '.join(needs)})")
    return found, missing
