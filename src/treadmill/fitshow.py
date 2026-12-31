"""The FitShow protocol: frames, questions, commands, states and the speed unit.

Pure protocol code, no Bluetooth. Every value comes from fitshow-bytes.md in the
"Drive the treadmill" epic, which also says how far each one can be trusted. Which
of these frames may be sent is decided elsewhere: `control.Controller` for the belt
tests, and `status_check.StatusLink`, which offers no way to send a command.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_EVEN, Decimal
from functools import reduce
from operator import xor

from treadmill.ftms import KMH_PER_MPH
from treadmill.gatt import Char, Service, short_uuid

SERVICE = "fff0"
WRITE = "fff2"
NOTIFY = "fff1"

HEADER, FOOTER = 0x02, 0x03
STATUS = 0x51
RANGE = b"\x50\x02"
SPEED = b"\x53\x02"  # followed by the speed and the incline, one byte each

IDLE, ENDED, COUNTDOWN, RUNNING, STOPPING = 0x00, 0x01, 0x02, 0x03, 0x04
ERROR, SAFETY_KEY, PAUSED = 0x05, 0x06, 0x0A

STATES = {
    IDLE: "idle",
    ENDED: "ended",
    COUNTDOWN: "start countdown",  # prd
    RUNNING: "running",  # prd
    STOPPING: "stopping",  # not at rest yet
    ERROR: "error",
    SAFETY_KEY: "stopped by the safety key",
    0x07: "study mode",
    PAUSED: "paused",  # prd
}


# --- frames ------------------------------------------------------------------


def encode_frame(payload: bytes) -> bytes:
    return bytes([HEADER]) + payload + bytes([reduce(xor, payload, 0), FOOTER])


def decode_frame(raw: bytes) -> bytes | None:
    """The payload, or None when the frame is not intact."""
    if len(raw) < 4 or raw[0] != HEADER or raw[-1] != FOOTER:
        return None
    payload = raw[1:-2]
    return payload if reduce(xor, payload, 0) == raw[-2] else None


# Questions: nothing moves.
STATUS_QUESTION = encode_frame(bytes([STATUS]))  # 02 51 51 03
RANGE_QUESTION = encode_frame(RANGE)  # 02 50 02 52 03
QUESTIONS = {STATUS_QUESTION: "what is your status?", RANGE_QUESTION: "what is your speed range?"}

# Commands.
START = encode_frame(b"\x53\x01" + bytes(8))  # sport id, mode and the rest all zero; also resumes
STOP = encode_frame(b"\x53\x03")
PAUSE = encode_frame(b"\x53\x06")


def target_speed(steps: int) -> bytes:
    """A set-speed command; one step is a tenth of a mile per hour."""
    return encode_frame(SPEED + bytes([steps, 0]))


def target_steps(raw: bytes) -> int | None:
    """The speed byte of a set-speed command without incline, or None for anything else."""
    payload = decode_frame(raw)
    if payload is None or len(payload) != 4 or payload[:2] != SPEED or payload[3] != 0:
        return None
    return payload[2]


# --- states ------------------------------------------------------------------


@dataclass(frozen=True)
class State:
    code: int
    seconds_left: int | None = None  # of a start countdown

    @property
    def name(self) -> str:
        return STATES.get(self.code, f"unknown state {self.code:02x}")

    def __str__(self) -> str:
        return self.name if self.seconds_left is None else f"{self.name}, {self.seconds_left} s left"


def read_state(raw: bytes) -> State | None:
    """The state in a status frame; None for anything else."""
    payload = decode_frame(raw)
    if payload is None or len(payload) < 2 or payload[0] != STATUS:
        return None
    seconds = payload[2] if payload[1] == COUNTDOWN and len(payload) > 2 else None
    return State(payload[1], seconds)


def read_status(raw: bytes) -> str | None:
    """The state in a status frame, in words; None for anything else."""
    state = read_state(raw)
    return state.name if state else None


# --- the speed unit ----------------------------------------------------------


@dataclass(frozen=True)
class SpeedUnit:
    """What one step of the speed byte means. Speeds are Decimal km/h, so nothing rounds."""

    name: str
    kmh_per_step: Decimal
    lowest: int  # steps

    def kmh(self, steps: int) -> Decimal:
        return steps * self.kmh_per_step

    def nearest_steps(self, kmh: Decimal) -> int:
        """At most 255, the most a byte holds; the cap is enforced where commands are written."""
        return min(255, int((kmh / self.kmh_per_step).quantize(Decimal(1), ROUND_HALF_EVEN)))

    def steps_within(self, kmh: Decimal) -> int:
        """The most steps that are not above `kmh`."""
        return min(255, int((kmh / self.kmh_per_step).quantize(Decimal(1), ROUND_FLOOR)))


MPH = SpeedUnit("mph", KMH_PER_MPH / 10, 10)
# The only range answer whose unit is known: the owner timed the belt (docs/hardware/fs-9f1b07.md).
_KNOWN_RANGE = (100, 10, 0)


@dataclass(frozen=True)
class SpeedRange:
    highest: int
    lowest: int
    unit_byte: int  # its meaning is not documented

    @property
    def unit(self) -> SpeedUnit | None:
        """Miles per hour for the one known answer; None, so no start, for any other.

        The numbers themselves do not tell the unit: 1.0 to 10.0 looks like km/h.
        """
        return MPH if (self.highest, self.lowest, self.unit_byte) == _KNOWN_RANGE else None


def is_range(raw: bytes) -> bool:
    """Whether this is meant as an answer to the range question, readable or not."""
    return raw[1:3] == RANGE


def read_range(raw: bytes) -> SpeedRange | None:
    payload = decode_frame(raw)
    if payload is None or len(payload) != 5 or payload[:2] != RANGE:
        return None
    return SpeedRange(*payload[2:])


# --- channels ----------------------------------------------------------------


def find_channels(services: list[Service]) -> tuple[Char, Char] | None:
    """The write and notify channels inside `fff0`, or None unless there is one of each."""
    chars = [c for s in services if short_uuid(s.uuid) == SERVICE for c in s.chars]
    writes = [c for c in chars if short_uuid(c.uuid) == WRITE and "write-without-response" in c.properties]
    notifies = [c for c in chars if short_uuid(c.uuid) == NOTIFY and "notify" in c.properties]
    if len(writes) != 1 or len(notifies) != 1:
        return None
    return writes[0], notifies[0]
