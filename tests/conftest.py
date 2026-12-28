"""No test may ever reach real Bluetooth (epic C4)."""

import bleak
import pytest


@pytest.fixture(autouse=True)
def no_real_bluetooth(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("a test tried to use real Bluetooth")

    # On the classes themselves, so a name imported earlier is guarded too.
    for cls in (bleak.BleakClient, bleak.BleakScanner):
        monkeypatch.setattr(cls, "__init__", refuse)
    for name in ("discover", "find_device_by_address", "find_device_by_name", "find_device_by_filter"):
        monkeypatch.setattr(bleak.BleakScanner, name, refuse)
