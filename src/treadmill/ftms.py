"""The treadmill's Fitness Machine Service: speed limits and frame reading.

Pure protocol code: bytes in, readings out, no Bluetooth. Only for reading: the
treadmill refuses control over FTMS, so commands go over FitShow. Every value
comes from ftms-bytes.md in the "Drive the treadmill" epic, which also says how
far each one can be trusted. Numbers are little-endian.

This treadmill reports speeds in 0.01 mph, although FTMS prescribes 0.01 km/h. They
are converted here, so every speed that leaves this module is a real km/h.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from treadmill.gatt import Char, Service, short_uuid

SERVICE = "1826"
DATA = "2acd"  # speed, distance, time, about once a second
TRAINING_STATUS = "2ad3"
MACHINE_STATUS = "2ada"

KMH_PER_MPH = Decimal("1.609344")

# Limits for requests, in real km/h; the units are 0.01 km/h.
MIN_KMH = 1.6  # the treadmill's 1 mph, which is slightly more
MIN_CAP_KMH = 1.7  # so a cap of 1.6 would leave no speed at all
MAX_KMH = 10.0
MIN_UNITS = 160
MIN_CAP_UNITS = 170
STEP_UNITS = 10  # speeds are asked for in steps of 0.1 km/h
SLOWEST = f"the slowest speed is {MIN_KMH} km/h (1 mile per hour)"
UINT16_MAX = 0xFFFF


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


def kmh(units: int) -> Decimal:
    """0.01 km/h as km/h, exactly."""
    return Decimal(units) / 100


def speed_units(kmh: float) -> int:
    """A requested speed in 0.01 km/h. Refuses below 1.6 km/h and off the 0.1 step.

    There is no upper limit here: the cap is enforced where commands are written.
    """
    units = _number(kmh, "The speed") * 100
    if units < MIN_UNITS:
        raise LimitError(f"The speed cannot be {kmh} km/h: {SLOWEST}")
    if units >= UINT16_MAX:
        return UINT16_MAX  # absurd, but it still reaches the cap
    if units % STEP_UNITS:
        raise LimitError(f"The speed must be in steps of 0.1 km/h, not {kmh}")
    return int(units)


def cap_units(kmh: float) -> int:
    """The speed cap in 0.01 km/h, rounded down to a step of 0.1 km/h."""
    units = _number(kmh, "The speed cap") * 100
    if units < MIN_CAP_UNITS:
        raise LimitError(
            f"The speed cap cannot be {kmh} km/h: {SLOWEST}, and 1 mile per hour is slightly more "
            f"than {MIN_KMH} km/h, so the cap must be at least {MIN_CAP_KMH} km/h"
        )
    if units > int(MAX_KMH * 100):
        raise LimitError(f"The speed cap must be at most {MAX_KMH} km/h, not {kmh}")
    return int(units) // STEP_UNITS * STEP_UNITS


def check_hold(seconds: float) -> float:
    if _number(seconds, "The hold time") < 0:
        raise LimitError(f"The hold time cannot be negative, not {seconds}")
    return float(seconds)


# --- frames ------------------------------------------------------------------


def _reported_kmh(raw: int) -> float:
    """A speed as the treadmill reports it, in 0.01 mph, in real km/h."""
    return float(raw * KMH_PER_MPH / 100)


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
        speed_kmh=None if speed is None else _reported_kmh(speed),
        distance_m=values.get("distance"),
        elapsed_s=values.get("elapsed"),
    )


UNKNOWN = "unknown"
IDLE = "idle"
RUNNING = "running"
PRE_WORKOUT = "pre-workout"
STOPPING = "stopping"  # Stop was accepted; the belt may still run down
PAUSED = "paused"
SAFETY_KEY = "stopped by the safety key"
CONTROL_LOST = "control lost"

_STATES = {
    (TRAINING_STATUS, b"\x00\x01"): IDLE,
    (TRAINING_STATUS, b"\x00\x0d"): RUNNING,
    (TRAINING_STATUS, b"\x00\x0e"): PRE_WORKOUT,
    (TRAINING_STATUS, b"\x00\x0f"): STOPPING,
    (MACHINE_STATUS, b"\x02\x01"): STOPPING,
    (MACHINE_STATUS, b"\x02\x02"): PAUSED,
    (MACHINE_STATUS, b"\x03"): SAFETY_KEY,
    (MACHINE_STATUS, b"\x04"): RUNNING,
    (MACHINE_STATUS, b"\xff"): CONTROL_LOST,
}


class Monitor:
    """The latest speed, distance, time and named state the treadmill reported.

    The speed is only the one the treadmill is set to: it proves neither that the
    belt moves nor that it stands still.
    """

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
                words.append(f"set to {frame.speed_kmh:.1f} km/h")  # not what the belt does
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
            return f"now set to {_reported_kmh(int.from_bytes(data[1:], 'little')):.1f} km/h"
        return None

    def readings(self) -> dict[str, object]:
        return {
            "speed_kmh": self.speed_kmh,
            "distance_m": self.distance_m,
            "elapsed_s": self.elapsed_s,
            "state": self.state,
        }


# --- channels ----------------------------------------------------------------

_REQUIRED = {DATA: ("notify",)}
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
