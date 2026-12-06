"""GATT layout logging and write/notify channel choice (docs/prd.md Appendix A)."""

from __future__ import annotations

from dataclasses import dataclass, field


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
