"""CLI paths with a fake Bluetooth stack: nothing found, channel failure, Ctrl-C."""

import asyncio

import bleak
import pytest

from treadmill import cli
from treadmill.devices import Device
from treadmill.gatt import full_uuid

FFE1, FFE4, FFF2 = full_uuid("ffe1"), full_uuid("ffe4"), full_uuid("fff2")


class FakeChar:
    def __init__(self, uuid, properties):
        self.uuid, self.properties = uuid, properties


class FakeService:
    def __init__(self, uuid, chars):
        self.uuid, self.characteristics = uuid, chars


class FakeClient:
    instances = []
    chars = [FakeChar(FFE1, ["write"]), FakeChar(FFE4, ["notify"])]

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

    async def start_notify(self, uuid, callback):
        self.calls.append(("start_notify", uuid))
        callback(None, bytearray(b"\x02\x51\x03\x52\x03"))
        self.subscribed.set()

    async def stop_notify(self, uuid):
        self.calls.append(("stop_notify", uuid))

    async def write_gatt_char(self, *a, **k):  # must never be called
        raise AssertionError("listen-only story wrote to the treadmill")


@pytest.fixture
def fake_ble(monkeypatch):
    FakeClient.instances = []
    monkeypatch.setattr(bleak, "BleakClient", FakeClient)
    return FakeClient


def _patch_scan(monkeypatch, devices):
    async def fake_scan(timeout):
        return devices

    monkeypatch.setattr(cli, "scan", fake_scan)


@pytest.mark.parametrize(
    "argv",
    [["scan"], ["listen"], ["listen", "--name", "FS-9f1b07"], ["listen", "--index", "0"]],
)
def test_nothing_found_says_so_and_exits_1(monkeypatch, capsys, argv):
    _patch_scan(monkeypatch, [])
    assert cli.main(argv) == 1
    assert cli.NOT_FOUND in capsys.readouterr().out


def test_name_not_matching_exits_1_without_connecting(monkeypatch, capsys, fake_ble):
    _patch_scan(monkeypatch, [Device("FS-other", "A")])
    assert cli.main(["listen", "--name", "FS-9f1b07"]) == 1
    assert cli.NOT_FOUND in capsys.readouterr().out
    assert fake_ble.instances == []


def test_listen_connects_to_chosen_device_prints_frames_and_stops_cleanly(capsys, fake_ble, tmp_path):
    async def run():
        task = asyncio.create_task(cli._listen(Device("FS-9f1b07", "ADDR-1"), tmp_path / "none.toml"))
        while not fake_ble.instances or not fake_ble.instances[0].subscribed.is_set():
            await asyncio.sleep(0)
        task.cancel()  # what asyncio.run does on Ctrl-C
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    client = fake_ble.instances[0]
    assert client.address == "ADDR-1"
    assert client.calls == ["connect", ("start_notify", FFE4), ("stop_notify", FFE4), "disconnect"]
    out = capsys.readouterr().out
    assert f"char {FFE1}  [write]" in out
    assert f"notify channel: {FFE4} (auto)" in out
    assert "02 51 03 52 03" in out


def test_ctrl_c_exits_0(monkeypatch, capsys):
    _patch_scan(monkeypatch, [Device("FS-9f1b07", "A")])

    async def interrupted(device, config_path):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_listen", interrupted)
    assert cli.main(["listen", "--index", "0"]) == 0
    assert "Stopped." in capsys.readouterr().out


def test_ambiguous_channels_without_config_exit_1(monkeypatch, capsys, fake_ble, tmp_path):
    monkeypatch.setattr(
        FakeClient, "chars", [FakeChar(FFE1, ["write"]), FakeChar(FFF2, ["write"]), FakeChar(FFE4, ["notify"])]
    )
    assert asyncio.run(cli._listen(Device("FS-9f1b07", "A"), tmp_path / "none.toml")) == 1
    out = capsys.readouterr().out
    assert "Cannot choose channels" in out and "several" in out
    assert fake_ble.instances[0].calls == ["connect", "disconnect"]


def test_ambiguous_channels_use_config(monkeypatch, capsys, fake_ble, tmp_path):
    monkeypatch.setattr(
        FakeClient, "chars", [FakeChar(FFE1, ["write"]), FakeChar(FFF2, ["write"]), FakeChar(FFE4, ["notify"])]
    )
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'[ble]\nwrite_uuid = "{FFF2}"\nnotify_uuid = "{FFE4}"\n')

    async def run():
        task = asyncio.create_task(cli._listen(Device("FS-9f1b07", "A"), cfg))
        while not fake_ble.instances or not fake_ble.instances[0].subscribed.is_set():
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    out = capsys.readouterr().out
    assert f"write channel:  {FFF2} (config)" in out
    assert "using write/notify UUIDs from config" in out


def test_index_pick_prints_the_list_it_indexes(monkeypatch, capsys):
    _patch_scan(monkeypatch, [Device("FS-9f1b07", "A"), Device("Other", "B")])
    monkeypatch.setattr(cli, "choose_device", lambda *a: None)
    assert cli.main(["listen", "--index", "1"]) == 1
    out = capsys.readouterr().out
    assert "[1] Other" in out


def test_missing_explicit_config_is_reported(monkeypatch, capsys, tmp_path):
    _patch_scan(monkeypatch, [Device("FS-9f1b07", "A")])
    assert cli.main(["listen", "--index", "0", "--config", str(tmp_path / "nope.toml")]) == 1
    assert "Config file not found" in capsys.readouterr().out
