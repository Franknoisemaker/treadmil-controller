"""The bleak link, with a stand-in client. Nothing here touches Bluetooth."""

import asyncio

import bleak
import pytest

from treadmill import belt_test
from treadmill.ble import BleakLink
from treadmill.gatt import full_uuid
from treadmill.simulator import SimulatedTreadmill


class Char:
    def __init__(self, uuid, properties, handle):
        self.uuid, self.properties, self.handle = uuid, properties, handle


class Svc:
    def __init__(self, uuid, chars):
        self.uuid, self.characteristics = uuid, chars


class FakeClient:
    """A bleak client in front of a simulated treadmill, with macOS's one write
    future per characteristic: an unwinding write removes whichever is there."""

    last = None
    disconnect_error = None
    hang_first_start = False
    absent = None  # short UUID of a channel or service this device lacks
    HANDLES = {41: "2ad9", 42: "2acd", 43: "2ad3", 44: "2ada"}

    def __init__(self, address, disconnected_callback=None):
        self.address, self.on_disconnect = address, disconnected_callback
        self.sim = SimulatedTreadmill(tick=0.01, latency=0.002)
        self.writes, self.futures, self.disconnected = [], {}, False
        FakeClient.last = self

    async def connect(self):
        await self.sim.connect(lambda: self.on_disconnect(self))
        decoy = Char(full_uuid("2ad9"), ["write", "indicate"], 9)
        ftms = [
            Char(full_uuid("2ad9"), ["write", "indicate"], 41),
            Char(full_uuid("2acd"), ["notify"], 42),
            Char(full_uuid("2ad3"), ["read", "notify"], 43),
            Char(full_uuid("2ada"), ["notify"], 44),
        ]
        self.services = [Svc(full_uuid("fff0"), [decoy, Char(full_uuid("fff2"), ["write"], 10)]),
                         Svc(full_uuid("1826"), [c for c in ftms if c.uuid != full_uuid(self.absent or "0000")])]
        self.services = [s for s in self.services if s.uuid != full_uuid(self.absent or "0000")]

    async def start_notify(self, handle, callback):
        await self.sim.subscribe(self.HANDLES[handle], lambda d: callback(None, bytearray(d)))

    async def write_gatt_char(self, handle, data, response=None):
        self.writes.append((handle, bytes(data), response))
        future = self.futures[handle] = asyncio.get_running_loop().create_future()
        try:
            await self.sim.write(bytes(data))
            if not (self.hang_first_start and data == b"\x07"):
                asyncio.get_running_loop().call_soon(self._confirm, handle)
            await future
        finally:
            del self.futures[handle]

    def _confirm(self, handle):
        if handle in self.futures and not self.futures[handle].done():
            self.futures[handle].set_result(None)

    async def disconnect(self):
        self.disconnected = True
        self.on_disconnect(self)  # bleak calls it for our own disconnect too
        await self.sim.close()
        if self.disconnect_error:
            raise self.disconnect_error


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(bleak, "BleakClient", FakeClient)
    return FakeClient


def run(tmp_path, **kw):
    return belt_test.run(BleakLink("ADDR"), speed=1.0, hold=0.03, cap=10, recordings=tmp_path, **kw)


def test_full_run_writes_with_response_to_the_ftms_control_point(client, tmp_path, capsys):
    assert run(tmp_path) == 0
    assert client.last.address == "ADDR" and client.last.disconnected
    assert client.last.writes == [
        (41, bytes.fromhex(x), True) for x in ("00", "07", "02 64 00", "08 01")
    ]
    out = capsys.readouterr().out
    assert "REAL treadmill" in out and "dropped" not in out


def test_failing_disconnect_does_not_mask_the_result(client, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(client, "disconnect_error", OSError("gone"))
    assert run(tmp_path) == 0
    assert "Disconnecting failed: OSError: gone" in capsys.readouterr().out


def test_stop_survives_a_hanging_write(client, monkeypatch, tmp_path):
    """With the answer lost too, Stop must not begin before the old write unwinds."""
    monkeypatch.setattr(client, "hang_first_start", True)
    real = SimulatedTreadmill.__init__
    monkeypatch.setattr(SimulatedTreadmill, "__init__", lambda s, **k: real(s, **k, silent={b"\x07"}))
    assert run(tmp_path, write_timeout=0.05) == 1
    assert [w[1] for w in client.last.writes] == [b"\x00"] + [b"\x07"] * 3 + [b"\x08\x01"]


@pytest.mark.parametrize("absent", ["1826", "2ad9", "2acd"])
def test_device_without_ftms(client, monkeypatch, tmp_path, capsys, absent):
    monkeypatch.setattr(client, "absent", absent)
    assert run(tmp_path) == 1
    out = capsys.readouterr().out
    assert "missing" in out and absent in out
    assert client.last.writes == [] and client.last.disconnected


def test_disconnect_callback_reports_a_drop(client):
    async def main():
        dropped = []
        link = BleakLink("ADDR")
        await link.connect(lambda: dropped.append(1))
        client.last.sim.drop()
        await link.close()
        return dropped

    assert asyncio.run(main())[0] == 1


def test_connect_failure_is_reported(client, monkeypatch, tmp_path, capsys):
    async def fail(self):
        raise OSError("not found")

    monkeypatch.setattr(client, "connect", fail)
    monkeypatch.setattr(client, "disconnect", lambda self: asyncio.sleep(0))
    assert run(tmp_path) == 1
    assert "could not connect: OSError: not found" in capsys.readouterr().out
    assert client.last.writes == []


def test_guard_blocks_real_bluetooth():
    with pytest.raises(AssertionError):
        bleak.BleakClient("x")
    with pytest.raises(AssertionError):
        bleak.BleakScanner()
    with pytest.raises(AssertionError):
        asyncio.run(BleakLink("x").connect(lambda: None))
