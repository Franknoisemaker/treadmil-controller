"""No test may ever reach real Bluetooth (epic C4)."""

import contextlib

import bleak
import pytest

from treadmill import session


@pytest.fixture(autouse=True)
def no_real_bluetooth(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("a test tried to use real Bluetooth")

    # On the classes themselves, so a name imported earlier is guarded too.
    for cls in (bleak.BleakClient, bleak.BleakScanner):
        monkeypatch.setattr(cls, "__init__", refuse)
    for name in ("discover", "find_device_by_address", "find_device_by_name", "find_device_by_filter"):
        monkeypatch.setattr(bleak.BleakScanner, name, refuse)


@pytest.fixture(autouse=True)
def no_caffeinate(monkeypatch, request):
    """No test keeps this Mac awake, except the ones about that (marked `keeps_awake`)."""
    if not request.node.get_closest_marker("keeps_awake"):
        monkeypatch.setattr(session, "keep_awake", lambda _say: contextlib.nullcontext())
