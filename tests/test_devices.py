import asyncio
from types import SimpleNamespace

import bleak
import pytest
from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason as Reason

from treadmill.cli import choose_device
from treadmill.devices import Device, format_device_list, is_treadmill_name, scan, scan_problem, select_device

DEVICES = [
    Device("FS-9f1b07", "AAAA-1"),
    Device("FS-123456", "AAAA-2"),
    Device("Headphones", "BBBB-1"),
    Device(None, "CCCC-1"),
]


@pytest.mark.parametrize(
    "name, expected",
    [("FS-9f1b07", True), ("FS-", True), ("LJJ-071B9F", True), ("ljj-071b9f", False), ("fs-9f1b07", False), ("Headphones", False), ("", False), (None, False)],
)
def test_is_treadmill_name(name, expected):
    assert is_treadmill_name(name) is expected


def test_list_shows_name_address_and_flags_fs_rows():
    rows = format_device_list(DEVICES).splitlines()
    assert rows[0].startswith("* [0] FS-9f1b07") and rows[0].endswith("AAAA-1")
    assert rows[1].startswith("* [1] FS-123456")
    assert rows[2].startswith("  [2] Headphones") and rows[2].endswith("BBBB-1")
    assert rows[3].startswith("  [3] (no name)")


def test_list_columns_stay_aligned_past_index_9():
    rows = format_device_list([Device(f"D{i}", f"ADDR{i}") for i in range(12)]).splitlines()
    assert rows[0].index("D0") == rows[11].index("D11")


@pytest.mark.parametrize(
    "index, name, expected",
    [
        (0, None, DEVICES[0]),
        (2, None, DEVICES[2]),
        (4, None, None),  # out of range
        (-1, None, None),
        (None, "FS-123456", DEVICES[1]),
        (None, "FS-9f1b0", None),  # exact name only
        (None, "FS-nothere", None),
        (None, None, None),
    ],
)
def test_select_device(index, name, expected):
    assert select_device(DEVICES, index=index, name=name) == expected


def test_select_from_empty_scan():
    assert select_device([], index=0) is None
    assert select_device([], name="FS-9f1b07") is None


def _ask(answer):
    def ask(_prompt):
        if isinstance(answer, BaseException):
            raise answer
        return answer

    return ask


def test_choose_by_flag_never_prompts():
    def no_prompt(_):
        raise AssertionError("prompted")

    assert choose_device(DEVICES, 1, None, no_prompt) == DEVICES[1]
    assert choose_device(DEVICES, None, "FS-9f1b07", no_prompt) == DEVICES[0]
    assert choose_device([], None, "FS-9f1b07", no_prompt) is None


@pytest.mark.parametrize(
    "answer, expected",
    [("1", DEVICES[1]), (" 0 ", DEVICES[0]), ("", None), ("x", None), ("9", None), (EOFError(), None)],
)
def test_choose_by_prompt(answer, expected):
    assert choose_device(DEVICES, None, None, _ask(answer)) == expected


def test_no_prompt_without_fs_device():
    others = [Device("Headphones", "BBBB-1")]
    assert choose_device(others, None, None, _ask("0")) is None


@pytest.mark.parametrize(
    "reason, wrong, to_do",
    [
        (Reason.POWERED_OFF, "Bluetooth is off.", "Turn it on"),
        (Reason.DENIED_BY_USER, "does not allow this app to use Bluetooth", "Privacy & Security > Bluetooth"),
        (Reason.DENIED_BY_UNKNOWN, "does not allow this app to use Bluetooth", "Privacy & Security > Bluetooth"),
        (Reason.DENIED_BY_SYSTEM, "A restriction on this Mac", "Ask whoever manages the Mac"),
        (Reason.NO_BLUETOOTH, "has no Bluetooth", "restart the Mac"),
        (Reason.NO_BLE_CENTRAL_ROLE, "has no Bluetooth", "restart the Mac"),
        (Reason.UNKNOWN, "Bluetooth is not available: bleak's words.", "scan again"),
    ],
)
def test_bluetooth_that_is_not_available_is_explained(reason, wrong, to_do):
    text = scan_problem(BleakBluetoothNotAvailableError("bleak's words.", reason))
    assert wrong in text and to_do in text
    assert "Reason" not in text and "('" not in text and "\n" not in text


def test_any_other_scan_error_keeps_its_text():
    text = scan_problem(OSError("the radio is on fire"))
    assert "OSError: the radio is on fire" in text and "scan again" in text
    assert "TimeoutError." in scan_problem(TimeoutError())


def test_a_scan_puts_likely_treadmills_first(monkeypatch):
    async def discover(**_options):
        found = [(None, None, "A-1"), ("Headphones", None, "A-2"), (None, "LJJ-071B9F", "A-4"), ("FS-123456", None, "A-3")]
        return {a: (SimpleNamespace(name=n, address=a), SimpleNamespace(local_name=local)) for n, local, a in found}

    monkeypatch.setattr(bleak.BleakScanner, "discover", discover)
    assert asyncio.run(scan(0)) == [
        Device("FS-123456", "A-3"), Device("LJJ-071B9F", "A-4"), Device("Headphones", "A-2"), Device(None, "A-1"),
    ]
    assert asyncio.run(scan(0, ("Head",)))[0] == Device("Headphones", "A-2")
