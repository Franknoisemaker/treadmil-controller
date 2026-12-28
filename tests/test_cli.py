"""CLI paths with a fake Bluetooth stack: nothing found, channel failure, reads, Ctrl-C."""

import asyncio

import bleak
import pytest

from treadmill import cli
from treadmill.config import Config
from treadmill.devices import Device
from treadmill.gatt import full_uuid

FFE1, FFE4, FFF2 = full_uuid("ffe1"), full_uuid("ffe4"), full_uuid("fff2")
MODEL, SPEED_RANGE, FTMS_DATA = full_uuid("2a24"), full_uuid("2ad4"), full_uuid("2acd")


class FakeChar:
    def __init__(self, uuid, properties, handle):
        self.uuid, self.properties, self.handle = uuid, properties, handle


class FakeService:
    def __init__(self, uuid, chars):
        self.uuid, self.characteristics = uuid, chars


class FakeClient:
    instances = []
    chars = [FakeChar(FFE1, ["write"], 1), FakeChar(FFE4, ["notify"], 2)]
    values = {}
    unsubscribable = set()

    def __init__(self, address):
        self.address = address
        self.is_connected = False
        self.calls = []
        self.subscribed = asyncio.Event()
        FakeClient.instances.append(self)

    @property
    def services(self):
        return [FakeService(full_uuid("ffe0"), self.chars)]

    async def __aenter__(self):
        self.is_connected = True
        self.calls.append("connect")
        return self

    async def __aexit__(self, *exc):
        self.is_connected = False
        self.calls.append("disconnect")

    async def read_gatt_char(self, handle):
        self.calls.append(("read", handle))
        value = self.values[handle]
        if isinstance(value, Exception):
            raise value
        return bytearray(value)

    async def start_notify(self, handle, callback):
        self.calls.append(("start_notify", handle))
        if handle in self.unsubscribable:
            raise RuntimeError("not permitted")
        callback(None, bytearray(b"\x02\x51\x03\x52\x03"))
        self.subscribed.set()

    async def stop_notify(self, handle):
        self.calls.append(("stop_notify", handle))

    async def write_gatt_char(self, *a, **k):  # must never be called
        raise AssertionError("listen-only story wrote to the treadmill")


@pytest.fixture
def fake_ble(monkeypatch):
    FakeClient.instances = []
    monkeypatch.setattr(bleak, "BleakClient", FakeClient)
    return FakeClient


def _patch_scan(monkeypatch, devices):
    async def fake_scan(timeout, prefixes=None):
        return devices

    monkeypatch.setattr(cli, "scan", fake_scan)


def _listen_until_subscribed_then_ctrl_c(fake_ble, config=Config()):
    async def run():
        task = asyncio.create_task(cli._listen(Device("LJJ-071B9F", "ADDR-1"), config))
        async with asyncio.timeout(2):
            while not (fake_ble.instances and fake_ble.instances[0].subscribed.is_set()):
                if task.done():
                    return task.result()
                await asyncio.sleep(0)
        await asyncio.sleep(0)
        task.cancel()  # what asyncio.run does on Ctrl-C
        with pytest.raises(asyncio.CancelledError):
            await task

    return asyncio.run(run())


@pytest.mark.parametrize(
    "argv",
    [["scan"], ["listen"], ["listen", "--name", "LJJ-071B9F"], ["listen", "--index", "0"]],
)
def test_nothing_found_says_so_and_exits_1(monkeypatch, capsys, argv):
    _patch_scan(monkeypatch, [])
    assert cli.main(argv) == 1
    assert cli.NOT_FOUND in capsys.readouterr().out


def test_scan_flags_ljj_treadmill(monkeypatch, capsys):
    _patch_scan(monkeypatch, [Device("LJJ-071B9F", "A"), Device("TV", "B")])
    assert cli.main(["scan"]) == 0
    out = capsys.readouterr().out
    assert "* [0] LJJ-071B9F" in out and "  [1] TV" in out


def test_scan_uses_config_prefixes(monkeypatch, capsys, tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[scan]\nname_prefixes = ["TV"]\n')
    _patch_scan(monkeypatch, [Device("LJJ-071B9F", "A"), Device("TV", "B")])
    assert cli.main(["scan", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert "  [0] LJJ-071B9F" in out and "* [1] TV" in out


def test_name_not_matching_exits_1_without_connecting(monkeypatch, capsys, fake_ble):
    _patch_scan(monkeypatch, [Device("FS-other", "A")])
    assert cli.main(["listen", "--name", "LJJ-071B9F"]) == 1
    assert cli.NOT_FOUND in capsys.readouterr().out
    assert fake_ble.instances == []


def test_listen_reads_values_prints_frames_and_stops_cleanly(monkeypatch, capsys, fake_ble):
    monkeypatch.setattr(
        FakeClient,
        "chars",
        [
            FakeChar(MODEL, ["read"], 10),
            FakeChar(SPEED_RANGE, ["read"], 11),
            FakeChar(FFE1, ["write"], 1),
            FakeChar(FFE4, ["notify"], 2),
            FakeChar(FTMS_DATA, ["notify"], 3),
            FakeChar(full_uuid("2ad9"), ["write", "indicate"], 4),
        ],
    )
    monkeypatch.setattr(FakeClient, "values", {10: b"FS-T1", 11: bytes([0x64, 0, 0xB0, 0x04, 0x0A, 0])})
    _listen_until_subscribed_then_ctrl_c(fake_ble)

    client = fake_ble.instances[0]
    assert client.address == "ADDR-1"
    assert client.calls == [
        "connect",
        ("read", 10), ("read", 11),
        ("start_notify", 2), ("start_notify", 3), ("start_notify", 4),
        ("stop_notify", 2), ("stop_notify", 3), ("stop_notify", 4),
        "disconnect",
    ]
    out = capsys.readouterr().out
    assert f"char {FFE1}  [write]" in out
    assert f"notify channel: {FFE4} (auto)" in out
    assert "2a24  46 53 2d 54 31  (model: 'FS-T1')" in out
    assert "(speed 1-12 km/h, step 0.1)" in out
    assert "Listening on ffe4, 2acd, 2ad9" in out
    assert "  ffe4  02 51 03 52 03" in out and "  2acd  02 51 03 52 03" in out


def test_failed_read_or_subscribe_is_reported_and_listening_continues(monkeypatch, capsys, fake_ble):
    monkeypatch.setattr(
        FakeClient,
        "chars",
        [FakeChar(MODEL, ["read"], 10), FakeChar(FFE1, ["write"], 1), FakeChar(FFE4, ["notify"], 2),
         FakeChar(FTMS_DATA, ["notify"], 3)],
    )
    monkeypatch.setattr(FakeClient, "values", {10: PermissionError("auth")})
    monkeypatch.setattr(FakeClient, "unsubscribable", {3})
    _listen_until_subscribed_then_ctrl_c(fake_ble)
    out = capsys.readouterr().out
    assert "2a24  read failed: PermissionError: auth" in out
    assert "could not subscribe to 2acd: RuntimeError: not permitted" in out
    assert "Listening on ffe4;" in out


def test_ctrl_c_exits_0(monkeypatch, capsys):
    _patch_scan(monkeypatch, [Device("LJJ-071B9F", "A")])

    async def interrupted(device, config):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_listen", interrupted)
    assert cli.main(["listen", "--index", "0"]) == 0
    assert "Stopped." in capsys.readouterr().out


def test_ambiguous_channels_without_config_exit_1(monkeypatch, capsys, fake_ble):
    monkeypatch.setattr(
        FakeClient, "chars",
        [FakeChar(FFE1, ["write"], 1), FakeChar(FFF2, ["write"], 2), FakeChar(FFE4, ["notify"], 3)],
    )
    assert asyncio.run(cli._listen(Device("LJJ-071B9F", "A"), Config())) == 1
    out = capsys.readouterr().out
    assert "Cannot choose channels" in out and "several" in out
    assert fake_ble.instances[0].calls == ["connect", "disconnect"]


def test_ambiguous_channels_use_config(monkeypatch, capsys, fake_ble):
    monkeypatch.setattr(
        FakeClient, "chars",
        [FakeChar(FFE1, ["write"], 1), FakeChar(FFF2, ["write"], 2), FakeChar(FFE4, ["notify"], 3)],
    )
    _listen_until_subscribed_then_ctrl_c(fake_ble, Config(write_uuid=FFF2, notify_uuid=FFE4))
    out = capsys.readouterr().out
    assert f"write channel:  {FFF2} (config)" in out
    assert "using write/notify UUIDs from config" in out


def test_index_pick_prints_the_list_it_indexes(monkeypatch, capsys):
    _patch_scan(monkeypatch, [Device("LJJ-071B9F", "A"), Device("Other", "B")])
    monkeypatch.setattr(cli, "choose_device", lambda *a, **k: None)
    assert cli.main(["listen", "--index", "1"]) == 1
    assert "[1] Other" in capsys.readouterr().out


def test_missing_explicit_config_is_reported(monkeypatch, capsys, tmp_path):
    _patch_scan(monkeypatch, [Device("LJJ-071B9F", "A")])
    assert cli.main(["listen", "--index", "0", "--config", str(tmp_path / "nope.toml")]) == 1
    assert "Config file not found" in capsys.readouterr().out
