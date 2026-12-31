"""The FitShow status check: its two questions, every result, and no Bluetooth."""

import asyncio
import json

import bleak
import pytest

from treadmill import cli, fitshow, ftms, status_check
from treadmill.ble import BleakStatusLink
from treadmill.devices import Device
from treadmill.gatt import full_uuid
from treadmill.simulator import SimulatedFitShow

FAST = {"listen": 0.05, "wait": 0.05, "watch": 0.05}


def run(link, tmp_path):
    code = status_check.run(link, tmp_path, **FAST)
    (path,) = tmp_path.glob("fitshow-status-*.jsonl")
    return code, [json.loads(line) for line in path.read_text().splitlines()]


def sim(**options):
    return SimulatedFitShow(tick=0.01, **options)


# --- frames ---


def test_question_and_documented_example_frame():
    assert fitshow.STATUS_QUESTION == bytes.fromhex("02515103")
    assert fitshow.encode_frame(b"\x53\x03") == bytes.fromhex("0253035003")  # docs/prd.md
    assert fitshow.decode_frame(bytes.fromhex("0253035003")) == b"\x53\x03"


@pytest.mark.parametrize("raw", ["", "0203", "0251035303", "0151035203", "0251035204", "faf12000"])
def test_broken_frames_are_not_read(raw):
    assert fitshow.decode_frame(bytes.fromhex(raw)) is None
    assert fitshow.read_status(bytes.fromhex(raw)) is None


@pytest.mark.parametrize(
    "payload, state",
    [("5100", "idle"), ("510205", "start countdown"), ("5103", "running"), ("5106", "stopped by the safety key"),
     ("510a", "paused"), ("5163", "unknown state 63"), ("5000", None), ("51", None)],
)
def test_status_in_words(payload, state):
    assert fitshow.read_status(fitshow.encode_frame(bytes.fromhex(payload))) == state


# --- the check ---


def test_an_answer_is_reported_and_recorded(tmp_path, capsys):
    link = sim()
    code, entries = run(link, tmp_path)
    assert (code, link.questions, link.range_questions, link.connected) == (0, 1, 1, False)
    out = capsys.readouterr().out
    assert "the FitShow channel answers. State: idle. Speed unit: mph." in out
    assert "raw answer: 02 50 02 64 0a 00 3c 03" in out
    assert entries[0]["simulated"] is True
    assert [e["bytes"] for e in entries if e["kind"] == "question"] == ["02 51 51 03", "02 50 02 52 03"]
    assert {"02 51 00 51 03", "02 50 02 64 0a 00 3c 03"} == {e["bytes"] for e in entries if e.get("channel") == "fff1"}
    assert [(e["unit"], e["bytes"]) for e in entries if e["kind"] == "unit"] == [("mph", "02 50 02 64 0a 00 3c 03")]
    assert entries[-1]["unit"] == "mph"
    assert (entries[-1]["answered"], entries[-1]["belt_moved"], entries[-1]["exit"]) == (True, False, 0)


@pytest.mark.parametrize("answer", [None, b"\x02\x51\x00\x00\x03", fitshow.encode_frame(b"\x50\x00")])
def test_no_status_is_asked_three_times_then_reported(tmp_path, capsys, answer):
    link = sim(answer=answer)
    code, entries = run(link, tmp_path)
    assert (code, link.questions) == (1, 3)
    assert "did not answer with a status" in capsys.readouterr().out
    assert entries[-1]["answered"] is False


@pytest.mark.parametrize(
    "payload, asked, code, says",
    [("5002640a00", 1, 0, "Speed unit: mph"), ("50023e0601", 1, 1, "speed unit is not clear"),
     ("5002640a01", 1, 1, "speed unit is not clear"), ("5002500500", 1, 1, "speed unit is not clear"),
     ("5002640a", 3, 1, "raw answer: 02 50 02 64 0a 3c 03"), (None, 3, 1, "raw answer: none")],
)
def test_the_speed_range(tmp_path, capsys, payload, asked, code, says):
    link = sim(range_answer=payload and fitshow.encode_frame(bytes.fromhex(payload)))
    assert run(link, tmp_path)[0] == code
    assert (link.questions, link.range_questions) == (1, asked)
    assert says in capsys.readouterr().out


def test_an_unreadable_range_does_not_replace_a_readable_one(tmp_path, capsys):
    class EchoesTheQuestion(SimulatedFitShow):
        async def ask_range(self):
            await super().ask_range()
            self.send("fff1", fitshow.RANGE_QUESTION)

    code, entries = run(EchoesTheQuestion(tick=0.01), tmp_path)
    assert code == 0 and entries[-1]["unit"] == "mph"
    assert "raw answer: 02 50 02 64 0a 00 3c 03" in capsys.readouterr().out


def test_a_link_offers_no_way_to_send_a_command():
    for link in (status_check.StatusLink, BleakStatusLink, SimulatedFitShow):
        assert not hasattr(link, "write")
    with pytest.raises(ValueError):
        asyncio.run(BleakStatusLink("addr")._ask(fitshow.STOP))


def test_a_belt_that_already_moves_is_not_asked(tmp_path, capsys):
    link = sim(speed=100)
    code, entries = run(link, tmp_path)
    assert (code, link.questions) == (1, 0)
    assert "PULL THE POWER PLUG" in capsys.readouterr().out
    assert entries[-1]["belt_moved"] is True


@pytest.mark.parametrize("answer", [None, fitshow.encode_frame(b"\x51\x03")])
def test_a_belt_that_moves_when_asked_ends_the_check(tmp_path, capsys, answer):
    link = sim(moves_when_asked=True, answer=answer)
    code, _ = run(link, tmp_path)
    assert (code, link.questions) == (1, 1)
    assert "PULL THE POWER PLUG" in capsys.readouterr().out


def test_a_lost_connection_is_reported(tmp_path, capsys):
    code, _ = run(sim(drops_when_asked=True), tmp_path)
    assert code == 1
    assert "the connection was lost" in capsys.readouterr().out


def test_nothing_is_sent_when_the_speed_is_not_reported(tmp_path, capsys):
    link = SimulatedFitShow(tick=60)
    code, _ = run(link, tmp_path)
    assert (code, link.questions) == (1, 0)
    assert "Nothing was sent" in capsys.readouterr().out


def test_nothing_is_sent_without_the_channel(tmp_path, capsys):
    link = sim(services=[])
    code, _ = run(link, tmp_path)
    assert (code, link.questions) == (1, 0)
    assert "no usable FitShow channel" in capsys.readouterr().out


# --- the real link, with a stand-in client ---


class Char:
    def __init__(self, uuid, properties, handle):
        self.uuid, self.properties, self.handle = full_uuid(uuid), properties, handle


class Svc:
    def __init__(self, uuid, chars):
        self.uuid, self.characteristics = full_uuid(uuid), chars


class FakeClient:
    services = [
        Svc("fff0", [Char("fff1", ["notify"], 11), Char("fff2", ["write-without-response"], 12)]),
        Svc("1826", [Char("2acd", ["notify"], 21), Char("2ad9", ["write", "indicate"], 22)]),
    ]
    writes = []

    def __init__(self, address, disconnected_callback):
        self.callbacks = {}

    async def connect(self):
        pass

    async def disconnect(self):
        pass

    async def start_notify(self, handle, callback):
        self.callbacks[handle] = callback
        if handle == 21:
            callback(None, bytearray(b"\x84\x05" + bytes(13)))

    async def write_gatt_char(self, handle, data, response):
        self.writes.append((handle, bytes(data), response))
        answer = "0251005103" if data == fitshow.STATUS_QUESTION else "025002640a003c03"
        self.callbacks[11](None, bytearray.fromhex(answer))


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(FakeClient, "writes", [])
    monkeypatch.setattr(bleak, "BleakClient", FakeClient)
    return FakeClient


def test_the_real_link_writes_only_the_questions_to_fff2(client, tmp_path):
    code, entries = run(BleakStatusLink("addr"), tmp_path)
    assert code == 0
    assert client.writes == [(12, bytes.fromhex("02515103"), False), (12, bytes.fromhex("0250025203"), False)]
    assert entries[0]["simulated"] is False


# --- the command ---


def _real(monkeypatch, answer, terminal=True):
    async def scan(*_a):
        return [Device("LJJ-071B9F", "addr")]

    monkeypatch.setattr(cli, "scan", scan)
    monkeypatch.setattr(cli, "_at_a_terminal", lambda: terminal)
    monkeypatch.setattr("builtins.input", lambda _prompt: answer)


@pytest.mark.parametrize("answer, terminal", [("yes", True), ("the belt may move", True), (cli.STATUS_CONFIRMATION, False)])
def test_real_needs_a_terminal_and_the_exact_text(monkeypatch, client, tmp_path, answer, terminal):
    _real(monkeypatch, answer, terminal)
    argv = ["fitshow-status", "--real", "--name", "LJJ-071B9F", "--recordings", str(tmp_path)]
    assert cli.main(argv) == 1
    assert client.writes == [] and not list(tmp_path.iterdir())


def test_real_runs_once_confirmed(monkeypatch, tmp_path):
    _real(monkeypatch, cli.STATUS_CONFIRMATION)
    ran = []
    monkeypatch.setattr(status_check, "run", lambda link, recordings: ran.append(link) or 0)
    assert cli.main(["fitshow-status", "--real", "--name", "LJJ-071B9F"]) == 0
    assert isinstance(ran[0], BleakStatusLink) and ran[0].address == "addr"


@pytest.mark.parametrize("extra", [["--name", "x"], ["--index", "0"], ["--real", "--simulate", "silent"]])
def test_mixed_options_are_refused(monkeypatch, extra):
    monkeypatch.setattr(status_check, "run", lambda *_a: pytest.fail("ran"))
    assert cli.main(["fitshow-status", *extra]) == 1


@pytest.mark.parametrize("extra, answer", [([], True), (["--simulate", "silent"], False)])
def test_without_real_it_is_simulated(monkeypatch, extra, answer):
    ran = []
    monkeypatch.setattr(status_check, "run", lambda link, recordings: ran.append(link) or 0)
    assert cli.main(["fitshow-status", *extra]) == 0
    assert ran[0].simulated and (ran[0].answer is not None) is answer and (ran[0].range_answer is not None) is answer


def test_the_prompt_names_both_questions():
    assert "02 51 51 03" in cli.STATUS_CONDITIONS and "02 50 02 52 03" in cli.STATUS_CONDITIONS


def test_the_prompt_says_that_both_questions_were_answered_before():
    assert "has answered both before" in cli.STATUS_CONDITIONS
    assert "tried" not in cli.STATUS_CONDITIONS and "within arm's reach" in cli.STATUS_CONDITIONS
