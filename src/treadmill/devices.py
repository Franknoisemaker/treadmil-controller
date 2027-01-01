"""Scanning for nearby BLE devices and picking the treadmill.

Only `scan` touches bleak; everything else works on plain `Device` records.
"""

from __future__ import annotations

from dataclasses import dataclass

from treadmill.session import describe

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


_ALLOW = (
    "Allow the app you started this from (your terminal) in System Settings > Privacy & Security > Bluetooth. "
    "Then quit that app, open it again and start anew."
)
_GENERAL_ADVICE = "Check that Bluetooth is on and allowed for your terminal app, then scan again."


def scan_problem(error: BaseException) -> str:
    """Why a scan failed, and what to do about it."""
    from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason as Reason

    if not isinstance(error, BleakBluetoothNotAvailableError):
        return f"The scan failed: {describe(error)}. {_GENERAL_ADVICE}"
    no_bluetooth = (
        "This Mac has no Bluetooth that the app can use. If it should have, restart the Mac. "
        "Otherwise use a computer with Bluetooth LE."
    )
    known = {
        Reason.POWERED_OFF: "Bluetooth is off. Turn it on in the menu bar or in System Settings, then scan again.",
        Reason.DENIED_BY_USER: f"macOS does not allow this app to use Bluetooth. {_ALLOW}",
        Reason.DENIED_BY_UNKNOWN: f"macOS does not allow this app to use Bluetooth. {_ALLOW}",
        Reason.DENIED_BY_SYSTEM: (
            "A restriction on this Mac, such as parental controls or a company's rules, does not allow this app to "
            "use Bluetooth. Ask whoever manages the Mac to allow it, then scan again."
        ),
        Reason.NO_BLUETOOTH: no_bluetooth,
        Reason.NO_BLE_CENTRAL_ROLE: no_bluetooth,
    }
    # Its `str` is that of a tuple.
    return known.get(error.reason) or f"Bluetooth is not available: {error.args[0]} {_GENERAL_ADVICE}"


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
