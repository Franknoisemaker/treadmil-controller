"""GATT layout logging, write/notify channel choice (docs/prd.md Appendix A),
and the read-only extras `listen` uses: readable values and every channel the
device can push data on.
"""

from __future__ import annotations

import struct
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

BASE_SUFFIX = "-0000-1000-8000-00805f9b34fb"


def full_uuid(short: str) -> str:
    """Expand a 16-bit UUID (`ffe1`) to its 128-bit Bluetooth base form."""
    return f"0000{short.lower()}-0000-1000-8000-00805f9b34fb"


KNOWN_WRITE = frozenset(full_uuid(u) for u in ("ffe1", "fff2", "ae01"))
KNOWN_NOTIFY = frozenset(full_uuid(u) for u in ("ffe4", "fff1", "ae02"))

WRITE_PROPS = {"write", "write-without-response"}


@dataclass(frozen=True)
class Char:
    uuid: str
    properties: tuple[str, ...]
    handle: int = 0  # bleak's handle; reads and subscriptions use it, so duplicate UUIDs are safe


@dataclass(frozen=True)
class Service:
    uuid: str
    chars: tuple[Char, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Channels:
    write: str
    notify: str
    source: str  # "auto" or "config"


class ChannelError(Exception):
    """The channels could not be chosen; the message says why."""


def read_services(bleak_services: Iterable[Any]) -> list[Service]:
    """bleak's services as plain records."""
    return [
        Service(
            uuid=s.uuid,
            chars=tuple(
                Char(uuid=c.uuid, properties=tuple(c.properties), handle=c.handle)
                for c in s.characteristics
            ),
        )
        for s in bleak_services
    ]


def format_layout(services: list[Service]) -> str:
    lines = []
    for s in services:
        lines.append(f"service {s.uuid}")
        for c in s.chars:
            lines.append(f"  char {c.uuid}  [{', '.join(c.properties)}]")
    return "\n".join(lines)


def normalize_uuid(uuid: str) -> str:
    """Lowercase; 16-bit short forms (`ffe1`) become the full 128-bit form."""
    uuid = uuid.strip().lower()
    return full_uuid(uuid) if len(uuid) == 4 else uuid


def _candidates(chars: list[Char], known: frozenset[str], props: set[str]) -> list[str]:
    # One entry per characteristic, so a UUID present twice counts as ambiguous.
    return sorted(
        c.uuid.lower() for c in chars if c.uuid.lower() in known and props & set(c.properties)
    )


def pick_channels(
    chars: list[Char], fallback_write: str | None = None, fallback_notify: str | None = None
) -> tuple[Channels, list[str]]:
    """Choose write and notify channels; returns them plus notes for the log.

    Exactly one known candidate of each kind is picked automatically. Otherwise
    the config UUIDs are used, provided they exist on the device with the
    needed property; failing that, ChannelError explains what was wrong.
    """
    writes = _candidates(chars, KNOWN_WRITE, WRITE_PROPS)
    notifies = _candidates(chars, KNOWN_NOTIFY, {"notify"})
    if len(writes) == 1 and len(notifies) == 1:
        return Channels(writes[0], notifies[0], "auto"), []

    notes = []
    for kind, found in (("write", writes), ("notify", notifies)):
        if len(found) != 1:
            state = "none" if not found else "several (" + ", ".join(found) + ")"
            notes.append(f"auto-detect: {state} of the known {kind} characteristics found")
    if not (fallback_write and fallback_notify):
        raise ChannelError(
            "; ".join(notes) + "; set write_uuid and notify_uuid under [ble] in config.toml"
        )

    write, notify = normalize_uuid(fallback_write), normalize_uuid(fallback_notify)
    for kind, uuid, props in (("write", write, WRITE_PROPS), ("notify", notify, {"notify"})):
        same = [c for c in chars if c.uuid.lower() == uuid]
        if len(same) > 1:
            raise ChannelError(
                "; ".join(notes) + f"; config {kind}_uuid {uuid} appears {len(same)} times on this device"
            )
        if not same or not props & set(same[0].properties):
            raise ChannelError(
                "; ".join(notes) + f"; config {kind}_uuid {uuid} is not a {kind} characteristic on this device"
            )
    notes.append("using write/notify UUIDs from config")
    return Channels(write, notify, "config"), notes


def short_uuid(uuid: str) -> str:
    """`0000fff1-0000-...` -> `fff1`; vendor 128-bit UUIDs are left whole."""
    u = uuid.lower()
    if u.startswith("0000") and u.endswith(BASE_SUFFIX):
        return u[4:8]
    return u


def readable_chars(chars: list[Char]) -> list[Char]:
    return [c for c in chars if "read" in c.properties]


def subscribable_chars(chars: list[Char]) -> list[Char]:
    return [c for c in chars if {"notify", "indicate"} & set(c.properties)]


# Device Information Service (0x180a) values that are text.
TEXT_VALUES = {
    full_uuid("2a29"): "manufacturer",
    full_uuid("2a24"): "model",
    full_uuid("2a25"): "serial",
    full_uuid("2a27"): "hardware rev",
    full_uuid("2a26"): "firmware rev",
    full_uuid("2a28"): "software rev",
}
SPEED_RANGE = full_uuid("2ad4")  # Fitness Machine: supported speed range
INCLINE_RANGE = full_uuid("2ad5")  # Fitness Machine: supported inclination range


def describe_value(uuid: str, data: bytes) -> str:
    """Raw hex always (it is the evidence), plus a reading where the meaning is standard."""
    raw = data.hex(" ") or "(empty)"
    u = uuid.lower()
    if u in TEXT_VALUES:
        return f"{raw}  ({TEXT_VALUES[u]}: {data.decode('utf-8', 'replace').rstrip(chr(0))!r})"
    if u == SPEED_RANGE and len(data) >= 6:
        lo, hi, step = struct.unpack_from("<HHH", data)
        return f"{raw}  (speed {lo / 100:g}-{hi / 100:g} km/h, step {step / 100:g})"
    if u == INCLINE_RANGE and len(data) >= 6:
        lo, hi, step = struct.unpack_from("<hhH", data)
        return f"{raw}  (incline {lo / 10:g}-{hi / 10:g} %, step {step / 10:g})"
    if data and all(32 <= b < 127 for b in data):
        return f"{raw}  ({data.decode('ascii')!r})"
    return raw
