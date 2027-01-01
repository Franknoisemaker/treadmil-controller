"""The bleak link, with a stand-in client. Nothing here touches Bluetooth."""

import asyncio
import time

import bleak
import pytest

from treadmill import belt_test, session
from treadmill.ble import BleakLink
from treadmill.fitshow import QUESTIONS, START, STOP
from treadmill.gatt import full_uuid
from treadmill.simulator import SPEED, SimulatedTreadmill, key_of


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
    hang_start = False
    dies_silently = False  # once a speed was written, and nobody is told
    absent = None  # short UUID of a channel or service this device lacks
    HANDLES = {11: "fff1", 42: "2acd", 43: "2ad3", 44: "2ada"}

    def __init__(self, address, disconnected_callback=None):
        self.address, self.on_disconnect = address, disconnected_callback
        self.sim = SimulatedTreadmill(tick=0.01, latency=0.002)
        self.writes, self.futures, self.disconnected = [], {}, False
        FakeClient.last = self

    async def connect(self):
        await self.sim.connect(lambda: self.on_disconnect(self))
        decoy = Char(full_uuid("fff2"), ["write", "write-without-response"], 9)
        fitshow = [Char(full_uuid("fff1"), ["notify"], 11), Char(full_uuid("fff2"), ["write-without-response"], 12)]
        ftms = [
            Char(full_uuid("2ad9"), ["write", "indicate"], 41),
            Char(full_uuid("2acd"), ["notify"], 42),
            Char(full_uuid("2ad3"), ["read", "notify"], 43),
            Char(full_uuid("2ada"), ["notify"], 44),
        ]
        absent = full_uuid(self.absent or "0000")
        self.services = [
            Svc(full_uuid(uuid), [c for c in chars if c.uuid != absent])
            for uuid, chars in (("ffc0", [decoy]), ("fff0", fitshow), ("1826", ftms))
            if full_uuid(uuid) != absent
        ]

    @property
    def is_connected(self):
        return self.sim.connected

    async def start_notify(self, handle, callback):
        await self.sim.subscribe(self.HANDLES[handle], lambda d: callback(None, bytearray(d)))

    async def write_gatt_char(self, handle, data, response=None):
        self.writes.append((handle, bytes(data), response))
        if not self.is_connected:
            return  # macOS reports no failure for a write without response
        future = self.futures[handle] = asyncio.get_running_loop().create_future()
        try:
            await self.sim.write(bytes(data))
            if not (self.hang_start and data == START):
                asyncio.get_running_loop().call_soon(self._confirm, handle)
            await future
            if self.dies_silently and key_of(data) == SPEED:
                self.sim.connected = False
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
    times = dict(watch_time=0.05, poll_interval=0.02, stop_try_timeout=1, learn_interval=0.2)
    return belt_test.run(BleakLink("ADDR"), speed=1.6, hold=0.03, cap=10, recordings=tmp_path, **{**times, **kw})


def test_full_run_writes_without_response_to_the_fitshow_channel(client, tmp_path, capsys):
    assert run(tmp_path) == 0
    assert client.last.address == "ADDR" and client.last.disconnected
    assert {(handle, response) for handle, _, response in client.last.writes} == {(12, False)}
    assert [data for _, data, _ in client.last.writes if data not in QUESTIONS] == [
        START, bytes.fromhex("02 53 02 0a 00 5b 03"), STOP
    ]
    out = capsys.readouterr().out
    assert "REAL treadmill" in out and "dropped" not in out


def test_failing_disconnect_does_not_mask_the_result(client, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(client, "disconnect_error", OSError("gone"))
    assert run(tmp_path) == 0
    assert "Disconnecting failed: OSError: gone" in capsys.readouterr().out


def test_stop_survives_a_hanging_write(client, monkeypatch, tmp_path):
    """Stop must not begin before the old write unwinds."""
    monkeypatch.setattr(client, "hang_start", True)
    assert run(tmp_path, write_timeout=0.05) == 1
    assert [w[1] for w in client.last.writes if w[1] not in QUESTIONS] == [START, STOP]


def test_a_link_that_dies_silently_ends_the_run(client, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(client, "dies_silently", True)
    assert run(tmp_path, answer_timeout=0.05) == 1
    out = capsys.readouterr().out
    assert "connection dropped" in out and session.PULL_THE_PLUG in out
    assert key_of(client.last.writes[-1][1]) == SPEED  # nothing is written to a dead link


@pytest.mark.parametrize("absent", ["1826", "2acd", "fff0", "fff1", "fff2"])
def test_device_without_a_channel_it_needs(client, monkeypatch, tmp_path, capsys, absent):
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


def test_a_run_reconnects_with_a_new_client(client, monkeypatch):
    """Also after an attempt that connected, but found no services: that one must be let go."""
    from treadmill import run as runs

    clients, treadmill = [], SimulatedTreadmill(tick=0.01, latency=0.002, as_real=True, reports_set_speed=True)
    fails = []

    class Shared(FakeClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.sim = treadmill
            clients.append(self)

        async def connect(self):
            await super().connect()
            if fails:
                raise fails.pop()

    monkeypatch.setattr(bleak, "BleakClient", Shared)

    async def main():
        entries, said = [], []
        r = runs.Run(
            BleakLink("ADDR"), 10.0, record=lambda kind, *a, **k: entries.append({"kind": kind, **k}), say=said.append,
            watch_time=0.05, poll_interval=0.02, learn_interval=0.2, try_timeout=0.2,
        )
        running = asyncio.create_task(r.conduct())

        async def until(condition):
            try:
                async with asyncio.timeout(5):
                    while not condition():
                        await asyncio.sleep(0.001)
            except TimeoutError:
                treadmill.drop()  # so that the run can end
                r.leave()
                raise AssertionError(said) from None

        await until(lambda: r._ready)
        r.start()
        await until(lambda: r.controller.is_running)
        treadmill.drop()
        assert r.readings().lost
        fails.append(TimeoutError())
        r.reconnect()
        await until(lambda: any("it took too long" in t or "TimeoutError." in t for t in said))
        assert clients[1].disconnected and clients[1].writes == []
        r.reconnect()
        await until(lambda: any("The belt is moving" in t for t in said) and r._ready)
        r.faster()
        await until(lambda: any("took over" in t and "1.8" in t for t in said))
        r.stop(time.monotonic())
        assert await running == 0
        assert len(clients) == 3 and [w[1] for w in clients[2].writes if w[1] not in QUESTIONS] == [
            bytes.fromhex("02 53 02 0b 00 5a 03"), STOP
        ]
        assert [e["kind"] for e in entries].count("disconnect") == 1

    asyncio.run(main())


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
