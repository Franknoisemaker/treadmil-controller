"""The FitShow protocol, as far as asking for the status needs it.

Pure protocol code, no Bluetooth. The frame format and the status codes marked
"prd" come from docs/prd.md, Appendix A; the question itself and the other codes
are general knowledge of the protocol. None of it was seen on this treadmill yet.
There is deliberately no command here that starts, stops or changes the belt.
"""

from __future__ import annotations

from functools import reduce
from operator import xor

from treadmill.gatt import Char, Service, short_uuid

SERVICE = "fff0"
WRITE = "fff2"
NOTIFY = "fff1"

HEADER, FOOTER = 0x02, 0x03
STATUS = 0x51

STATES = {
    0x00: "idle",
    0x01: "ended",
    0x02: "start countdown",  # prd
    0x03: "running",  # prd
    0x04: "stopped",  # prd
    0x05: "error",
    0x06: "stopped by the safety key",
    0x07: "study mode",
    0x0A: "paused",  # prd
}


def encode_frame(payload: bytes) -> bytes:
    return bytes([HEADER]) + payload + bytes([reduce(xor, payload, 0), FOOTER])


def decode_frame(raw: bytes) -> bytes | None:
    """The payload, or None when the frame is not intact."""
    if len(raw) < 4 or raw[0] != HEADER or raw[-1] != FOOTER:
        return None
    payload = raw[1:-2]
    return payload if reduce(xor, payload, 0) == raw[-2] else None


STATUS_QUESTION = encode_frame(bytes([STATUS]))  # 02 51 51 03


def read_status(raw: bytes) -> str | None:
    """The state in a status frame, in words; None for anything else."""
    payload = decode_frame(raw)
    if payload is None or len(payload) < 2 or payload[0] != STATUS:
        return None
    return STATES.get(payload[1], f"unknown state {payload[1]:02x}")


def find_channels(services: list[Service]) -> tuple[Char, Char] | None:
    """The write and notify channels inside `fff0`, or None unless there is one of each."""
    chars = [c for s in services if short_uuid(s.uuid) == SERVICE for c in s.chars]
    writes = [c for c in chars if short_uuid(c.uuid) == WRITE and "write-without-response" in c.properties]
    notifies = [c for c in chars if short_uuid(c.uuid) == NOTIFY and "notify" in c.properties]
    if len(writes) != 1 or len(notifies) != 1:
        return None
    return writes[0], notifies[0]
