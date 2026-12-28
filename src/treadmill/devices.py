"""Scanning for nearby BLE devices and picking the treadmill.

Only `scan` touches bleak; everything else works on plain `Device` records.
"""

from __future__ import annotations

from dataclasses import dataclass

# FS- is the FitShow app's name for a unit; LJJ- is what FS-9f1b07's module
# actually advertises (LJJ-071B9F). config.toml [scan] name_prefixes overrides.
DEFAULT_PREFIXES: tuple[str, ...] = ("FS-", "LJJ-")


@dataclass(frozen=True)
class Device:
    name: str | None
    address: str


def is_treadmill_name(name: str | None, prefixes: tuple[str, ...] = DEFAULT_PREFIXES) -> bool:
    return bool(name) and name.startswith(tuple(prefixes))


def format_device_list(devices: list[Device], prefixes: tuple[str, ...] = DEFAULT_PREFIXES) -> str:
    """One numbered row per device; likely treadmills are marked with `*`."""
    width = len(str(max(len(devices) - 1, 0))) + 2
    lines = []
    for i, d in enumerate(devices):
        mark = "*" if is_treadmill_name(d.name, prefixes) else " "
        lines.append(f"{mark} {f'[{i}]':<{width}} {d.name or '(no name)':<24} {d.address}")
    return "\n".join(lines)


def select_device(
    devices: list[Device], index: int | None = None, name: str | None = None
) -> Device | None:
    """Pick by list index or by exact name; None when nothing matches."""
    if index is not None:
        if 0 <= index < len(devices):
            return devices[index]
        return None
    if name is not None:
        matches = [d for d in devices if d.name == name]
        return matches[0] if matches else None
    return None


async def scan(timeout: float, prefixes: tuple[str, ...] = DEFAULT_PREFIXES) -> list[Device]:
    """Scan for `timeout` seconds; treadmill candidates first, then by name."""
    from bleak import BleakScanner

    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    devices = [
        Device(name=ble.name or adv.local_name, address=ble.address)
        for ble, adv in found.values()
    ]
    devices.sort(key=lambda d: (not is_treadmill_name(d.name, prefixes), d.name is None, d.name or "", d.address))
    return devices
