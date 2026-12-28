"""The whole test, from the command line down, on simulated or stand-in links."""

import asyncio
import os
import signal
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from treadmill import belt_test, cli
from treadmill.devices import Device
from treadmill.recording import load_recording, replay
from treadmill.simulator import SPEED, SimulatedTreadmill

FAST = dict(
    write_timeout=0.1, answer_timeout=0.1, stop_try_timeout=0.1, standstill_timeout=0.2,
    unwind_timeout=0.05, retry_delay=0.001,
)
CONTROL, START, STOP = b"\x00", b"\x07", b"\x08\x01"


def rehearse(tmp_path, *, speed=1.0, hold=0.03, cap=10.0, timeouts={}, sim=None, **faults):
    """Returns (exit code, simulator, recording entries)."""
    sim = sim or SimulatedTreadmill(**{"tick": 0.01, "latency": 0.002, **faults})
    code = belt_test.run(sim, speed=speed, hold=hold, cap=cap, recordings=tmp_path, **{**FAST, **timeouts})
    (path,) = tmp_path.glob("*.jsonl")
    return code, sim, load_recording(path)


def commands(entries):
    return [e["bytes"] for e in entries if e["kind"] == "command"]


def check_recording(entries, sim):
    assert entries[0]["kind"] == "run" and entries[0]["simulated"] is True
    assert entries[-1]["kind"] == "end"
    assert [bytes.fromhex(b) for b in commands(entries)] == sim.writes
    assert all(e["channel"] == "2ad9" for e in entries if e["kind"] == "command")
    for e in entries:
        assert e["t"]
    assert replay(entries).readings().items() <= entries[-1].items()


def test_rehearsal(tmp_path, capsys):
    code, sim, entries = rehearse(tmp_path)
    out = capsys.readouterr().out
    assert code == 0
    assert out.startswith("SIMULATED")
    assert commands(entries) == ["00", "07", "02 64 00", "08 01"]
    for name in ("take control", "start", "set speed 1 km/h", "stop"):
        assert f"-> {name}  (" in out and f"<- {name}: accepted" in out
    check_recording(entries, sim)
    assert [e["bytes"] for e in entries if e["kind"] == "answer"] == ["80 00 01", "80 07 01", "80 02 01", "80 08 01"]
    assert entries[-1]["stop_confirmed"] is True and entries[-1]["state"] == "idle"


@pytest.mark.parametrize("cap, written", [(10, "02 e8 03"), (5, "02 f4 01")])
def test_over_cap_request(tmp_path, capsys, cap, written):
    code, _, entries = rehearse(tmp_path, speed=12, cap=cap, timeouts={"standstill_timeout": 2})
    assert code == 0 and commands(entries)[2] == written
    assert f"lowered from 12 to the cap, {cap} km/h" in capsys.readouterr().out


@pytest.mark.parametrize(
    "faults, says, stops",
    [
        ({"refuse": {CONTROL: 5}}, "'take control' was refused: control not permitted", 0),
        ({"refuse": {START: 4}}, "'start' was refused: operation failed", 1),
        ({"silent": {SPEED}}, "'set speed 1 km/h' was not answered", 1),
        ({"write_errors": {START: 9}}, "'start' could not be written", 1),
        ({"hangs": {SPEED: 9}}, "'set speed 1 km/h' could not be written", 1),
    ],
)
def test_failures_name_the_command_and_stop(tmp_path, capsys, faults, says, stops):
    code, sim, entries = rehearse(tmp_path, **faults)
    out = capsys.readouterr().out
    assert code == 1 and says in out and belt_test.PULL_THE_PLUG not in out
    assert sim.writes.count(STOP) == stops
    assert says in entries[-1]["outcome"]
    check_recording(entries, sim)


@pytest.mark.parametrize(
    "faults",
    [
        {"refuse": {STOP: 4}}, {"silent": {STOP}}, {"write_errors": {STOP: 9}}, {"hangs": {STOP: 9}},
        {"ignores_stop": True}, {"goes_quiet_on_stop": True}, {"drop_on": SPEED}, {"drop_on": STOP},
    ],
)
def test_unconfirmed_stop_says_pull_the_plug(tmp_path, capsys, faults):
    code, sim, entries = rehearse(tmp_path, **faults)
    assert code == 1 and belt_test.PULL_THE_PLUG in capsys.readouterr().out
    assert STOP in sim.writes and entries[-1]["stop_confirmed"] is False
    assert entries[-1]["outcome"] != "completed"
    check_recording(entries, sim)


def test_plug_warning_survives_a_closed_output(tmp_path, monkeypatch, capsys):
    def closed(_text):
        raise BrokenPipeError

    with monkeypatch.context() as m:
        m.setattr(sys, "stdout", SimpleNamespace(write=closed, flush=lambda: None))
        code, _, _ = rehearse(tmp_path, ignores_stop=True)
    assert code == 1 and belt_test.PULL_THE_PLUG in capsys.readouterr().err


def test_unexpected_error_after_start_still_stops(tmp_path, monkeypatch, capsys):
    async def broken(_self, _kmh):
        raise RuntimeError("a bug")

    monkeypatch.setattr(belt_test.Controller, "set_speed", broken)
    code, sim, entries = rehearse(tmp_path)
    assert code == 1 and sim.writes == [CONTROL, START, STOP]
    assert "RuntimeError: a bug" in capsys.readouterr().out
    assert entries[-1]["stop_confirmed"] is True


def test_cancelling_the_test_during_the_hold_still_stops():
    sim = SimulatedTreadmill(tick=0.01, latency=0.002)
    entries = []

    async def main():
        test = asyncio.create_task(
            belt_test.run_test(sim, speed=1.0, hold=30, cap=10.0, say=lambda text: None,
                               record=lambda kind, *a, **extra: entries.append((kind, extra)), **FAST)
        )
        async with asyncio.timeout(5):
            while not sim.speed:
                await asyncio.sleep(0.001)
        test.cancel()
        with pytest.raises(asyncio.CancelledError):
            await test

    asyncio.run(main())
    assert sim.writes[-1] == STOP and not sim.running
    kind, end = entries[-1]
    assert kind == "end" and end["stop_confirmed"] and end["outcome"] == "the app was cancelled"


@pytest.mark.parametrize("missing, named", [({"1826"}, ["1826", "2ad9", "2acd"]), ({"2ad9"}, ["2ad9"]),
                                            ({"2acd"}, ["2acd"]), ({"2ad9", "2acd"}, ["2ad9", "2acd"])])
def test_missing_channels(tmp_path, capsys, missing, named):
    code, sim, _ = rehearse(tmp_path, missing=missing)
    out = capsys.readouterr().out
    assert code == 1 and sim.writes == [] and all(n in out for n in named)


def test_missing_state_channels_are_no_obstacle(tmp_path):
    assert rehearse(tmp_path, missing={"2ad3", "2ada"})[0] == 0


@pytest.mark.parametrize("how, says", [("drop", "connection dropped"), ("ff", "control was lost")])
def test_losing_the_treadmill_during_the_hold(tmp_path, capsys, how, says):
    class Fails(SimulatedTreadmill):
        def data_frame(self):
            if self.speed:  # moving, so the hold is under way
                loop = asyncio.get_running_loop()
                loop.call_soon(self.drop) if how == "drop" else loop.call_soon(self.send, "2ada", b"\xff")
            return super().data_frame()

    began = time.monotonic()
    code, sim, entries = rehearse(tmp_path, sim=Fails(tick=0.05, latency=0.002), hold=30)
    assert time.monotonic() - began < 10  # did not sit out the hold
    out = capsys.readouterr().out
    assert code == 1 and says in out and sim.writes[-1] == STOP
    assert (belt_test.PULL_THE_PLUG in out) == (how == "drop")
    check_recording(entries, sim)


@pytest.mark.parametrize("channel, required", [("2ad9", True), ("2acd", True), ("2ad3", False), ("2ada", False)])
def test_failed_subscription(tmp_path, capsys, channel, required):
    class Unsubscribable(SimulatedTreadmill):
        async def subscribe(self, c, on_data):
            if c == channel:
                raise OSError("not permitted")
            await super().subscribe(c, on_data)

    code, sim, _ = rehearse(tmp_path, sim=Unsubscribable(tick=0.01, latency=0.002))
    assert f"could not subscribe to {channel}" in capsys.readouterr().out
    assert code == (1 if required else 0)
    assert (sim.writes == []) == required


@pytest.mark.parametrize("faults, expected", [({}, 0), ({"refuse": {SPEED: 4}}, 1)])
def test_hanging_disconnect(tmp_path, monkeypatch, capsys, faults, expected):
    class NeverCloses(SimulatedTreadmill):
        async def close(self):
            await asyncio.sleep(30)

    monkeypatch.setattr(belt_test, "CLOSE_TIMEOUT", 0.05)
    code, _, entries = rehearse(tmp_path, sim=NeverCloses(tick=0.01, latency=0.002, **faults))
    assert code == expected and "took too long" in capsys.readouterr().out
    assert entries[-1]["kind"] == "end" and entries[-1]["exit"] == expected


# --- signals ---


def signal_when(condition, signums):
    """Deliver real signals to this process once `condition()` holds."""

    def wait():
        end = time.monotonic() + 3
        while not condition() and time.monotonic() < end:
            time.sleep(0.001)
        for s in signums:
            os.kill(os.getpid(), s)
            time.sleep(0.003)

    thread = threading.Thread(target=wait)
    thread.start()
    return thread


@pytest.mark.parametrize(
    "signums", [[signal.SIGINT], [signal.SIGTERM], [signal.SIGHUP], [signal.SIGTSTP], [signal.SIGQUIT],
                [signal.SIGINT] * 5 + [signal.SIGTERM]]
)
def test_signals_during_the_hold(tmp_path, signums):
    before = [signal.getsignal(s) for s in belt_test.STOP_SIGNALS]
    # A slow last frame keeps the Stop sequence open while the later signals land.
    sim = SimulatedTreadmill(tick=0.3, latency=0.002)
    thread = signal_when(lambda: sim.speed > 0, signums)
    code, _, entries = rehearse(tmp_path, sim=sim, hold=30, timeouts={"standstill_timeout": 3})
    thread.join()
    assert code == 0
    assert commands(entries) == ["00", "07", "02 64 00", "08 01"]
    stop = next(e for e in entries if e.get("bytes") == "08 01")
    assert 0 <= stop["since_stop_ms"] < 500
    assert [signal.getsignal(s) for s in belt_test.STOP_SIGNALS] == before


class ActsDuringHold(SimulatedTreadmill):
    """Calls `act(self)` on the event loop once, during the hold."""

    act = None
    frames = 0

    def data_frame(self):
        self.frames += len(self.writes) == 3  # by the third one, set speed has been answered
        if self.frames == 3 and self.act:
            act, self.act = self.act, None
            asyncio.get_running_loop().call_soon(act, self)
        return super().data_frame()


def test_recorded_delay_includes_a_blocked_event_loop(tmp_path):
    def signal_then_block(_sim):
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(0.25)

    sim = ActsDuringHold(tick=0.01, latency=0.002)
    sim.act = signal_then_block
    code, _, entries = rehearse(tmp_path, sim=sim, hold=30)
    assert code == 0
    assert next(e for e in entries if e.get("bytes") == "08 01")["since_stop_ms"] >= 200


@pytest.mark.parametrize("raw, state", [(b"\x03", "stopped by the safety key"), (b"\x02\x01", "stopped")])
def test_treadmill_stopping_by_itself_ends_the_run(tmp_path, capsys, raw, state):
    sim = ActsDuringHold(tick=0.01, latency=0.002)
    sim.act = lambda s: s.send("2ada", raw)
    code, _, entries = rehearse(tmp_path, sim=sim, hold=3)
    assert code == 1 and commands(entries) == ["00", "07", "02 64 00", "08 01"]
    assert entries[-1]["outcome"].endswith(f": {state}")
    assert f"without being asked: {state}." in capsys.readouterr().out


def test_paused_report_does_not_end_the_run(tmp_path):
    sim = ActsDuringHold(tick=0.01, latency=0.002)
    sim.act = lambda s: s.send("2ada", b"\x02\x02")
    code, _, entries = rehearse(tmp_path, sim=sim, hold=0.1)
    assert code == 0 and sim.act is None and entries[-1]["outcome"] == "completed"


def test_ctrl_c_during_stop_after_a_refusal_still_exits_1(tmp_path):
    sim = SimulatedTreadmill(tick=0.3, latency=0.002, refuse={SPEED: 4})
    thread = signal_when(lambda: STOP in sim.writes, [signal.SIGINT])
    code, _, entries = rehearse(tmp_path, sim=sim, timeouts={"standstill_timeout": 3})
    thread.join()
    assert code == 1 and "refused" in entries[-1]["outcome"]
    assert sim.writes.count(STOP) == 1 and entries[-1]["stop_confirmed"] is True


@pytest.mark.parametrize("n, key", [(1, CONTROL), (2, START), (3, SPEED)])
def test_ctrl_c_while_a_command_is_unanswered(tmp_path, n, key):
    sim = SimulatedTreadmill(tick=0.05, latency=0.002, silent={key})
    thread = signal_when(lambda: len(sim.writes) == n, [signal.SIGINT])
    code, _, entries = rehearse(tmp_path, sim=sim, timeouts={"answer_timeout": 5})
    thread.join()
    assert code == 0 and commands(entries)[n:] == ["08 01"]


def test_ctrl_c_before_start_with_stop_refused(tmp_path, capsys):
    sim = SimulatedTreadmill(tick=0.05, latency=0.002, silent={CONTROL}, refuse={STOP: 5})
    thread = signal_when(lambda: sim.writes, [signal.SIGINT])
    code, _, _ = rehearse(tmp_path, sim=sim, timeouts={"answer_timeout": 5})
    thread.join()
    out = capsys.readouterr().out
    assert code == 1 and belt_test.NEVER_STARTED in out and belt_test.PULL_THE_PLUG not in out


def test_ctrl_c_while_connecting_sends_nothing(tmp_path):
    connecting = threading.Event()

    class Slow(SimulatedTreadmill):
        async def connect(self, on_drop):
            connecting.set()
            await asyncio.sleep(30)

    thread = signal_when(connecting.is_set, [signal.SIGINT])
    code, sim, _ = rehearse(tmp_path, sim=Slow())
    thread.join()
    assert code == 1 and sim.writes == []


def test_blocked_terminal_does_not_delay_stop(tmp_path, monkeypatch):
    """As when the owner pauses the terminal with Ctrl-S."""
    release = threading.Event()
    monkeypatch.setattr(belt_test, "_print", lambda text: release.wait(5))
    sim = SimulatedTreadmill(tick=0.01, latency=0.002)
    seen = []

    def let_go_after_stop():
        while STOP not in sim.writes and not release.wait(0.001):
            pass
        seen.append(release.is_set())
        release.set()

    thread = threading.Thread(target=let_go_after_stop)
    thread.start()
    code, _, _ = rehearse(tmp_path, sim=sim)
    thread.join()
    assert code == 0 and seen == [False]


def test_failing_recording_does_not_prevent_stop(tmp_path, monkeypatch, capsys):
    from treadmill.recording import Recorder

    real = Recorder._append

    def disk_full(self, line):
        if '"command"' in line:
            raise OSError("disk full")
        real(self, line)

    monkeypatch.setattr(Recorder, "_append", disk_full)
    sim = SimulatedTreadmill(tick=0.01, latency=0.002)
    code, _, _ = rehearse(tmp_path, sim=sim)
    assert code == 1 and sim.writes[-1] == STOP
    assert "INCOMPLETE: disk full" in capsys.readouterr().out


# --- command line ---


@pytest.fixture
def quick_cli(monkeypatch, tmp_path):
    """`belt-test` on a quick simulator, from a folder without config.toml."""
    sims = []

    def make():
        sims.append(SimulatedTreadmill(tick=0.01, latency=0.002))
        return sims[-1]

    monkeypatch.setattr(cli, "SimulatedTreadmill", make)
    monkeypatch.chdir(tmp_path)
    return sims


def test_defaults(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(belt_test, "run", lambda link, **k: seen.update(k, link=link) or 0)
    assert cli.main(["belt-test"]) == 0
    assert isinstance(seen["link"], SimulatedTreadmill)
    assert (seen["speed"], seen["hold"], seen["cap"]) == (1.0, 20.0, 10.0)


def test_cli_run_with_config_cap(quick_cli, tmp_path):
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 5\n")
    assert cli.main(["belt-test", "--speed", "12", "--hold", "0"]) == 0
    assert quick_cli[0].writes[2] == bytes.fromhex("02 f4 01")
    assert len(list((tmp_path / "recordings").iterdir())) == 1


@pytest.mark.parametrize(
    "argv",
    [["--speed", "0.9"], ["--speed", "nan"], ["--speed", "1.25"], ["--hold", "-1"], ["--hold", "nan"],
     ["--hold", "inf"], ["--name", "LJJ-071B9F"], ["--index", "0"]],
)
def test_bad_request(quick_cli, tmp_path, capsys, argv):
    assert cli.main(["belt-test", *argv]) == 1
    assert "Nothing was sent" in capsys.readouterr().out
    assert quick_cli == [] and list(tmp_path.iterdir()) == []


def test_bad_cap_stops_belt_test_but_not_scan(quick_cli, tmp_path, monkeypatch, capsys):
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 10.1\n")
    assert cli.main(["belt-test"]) == 1
    assert "10.1" in capsys.readouterr().out and quick_cli == []

    async def fake_scan(timeout, prefixes=None):
        return [Device("LJJ-071B9F", "A")]

    monkeypatch.setattr(cli, "scan", fake_scan)
    assert cli.main(["scan"]) == 0


def test_ctrl_c_while_saving_the_recording(quick_cli, monkeypatch, capsys):
    from treadmill.recording import Recorder

    real_close = Recorder.close

    def interrupted(self):
        real_close(self)
        raise KeyboardInterrupt

    monkeypatch.setattr(Recorder, "close", interrupted)
    assert cli.main(["belt-test", "--hold", "0"]) == 1
    out = capsys.readouterr().out
    assert "Recording: " in out and "may be incomplete" in out and "Stopped.\n" not in out


def test_recording_cannot_be_created(quick_cli, tmp_path, capsys):
    (tmp_path / "file").write_text("")
    assert cli.main(["belt-test", "--recordings", str(tmp_path / "file")]) == 1
    assert "Cannot create the recording" in capsys.readouterr().out
    assert quick_cli[0].writes == []


# --- --real, with stand-ins for the scan, the terminal and the link ---


@pytest.fixture
def real(monkeypatch, tmp_path):
    stage = SimpleNamespace(links=[], scans=[], answer=cli.CONFIRMATION, asked=False, terminal_check=cli._at_a_terminal)

    async def fake_scan(timeout, prefixes=None):
        stage.scans.append(timeout)
        return [Device("LJJ-071B9F", "ADDR-1")]

    def make_link(address):
        assert stage.asked, "the link was made before the confirmation"
        link = SimulatedTreadmill(tick=0.01, latency=0.002)
        link.simulated = False
        stage.links.append(address)
        return link

    def fake_input(prompt):
        stage.asked = True
        if isinstance(stage.answer, BaseException):
            raise stage.answer
        return stage.answer

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "scan", fake_scan)
    monkeypatch.setattr(cli, "BleakLink", make_link)
    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(cli, "_at_a_terminal", lambda: True)
    return stage


ARGV = ["belt-test", "--real", "--name", "LJJ-071B9F", "--hold", "0"]


def test_real_confirmed(real, tmp_path, capsys):
    assert cli.main(ARGV) == 0
    out = capsys.readouterr().out
    assert real.links == ["ADDR-1"]
    for condition in ("beside the belt, not on it", "within arm's reach", "FTMS specification", "1.0 km/h"):
        assert condition in out
    assert out.index("THIS WILL MOVE") < out.index("REAL treadmill")
    (path,) = (tmp_path / "recordings").iterdir()
    assert path.name.endswith("-real.jsonl") and load_recording(path)[0]["simulated"] is False


def test_real_index_picks_that_device(real, monkeypatch, capsys):
    async def two_devices(timeout, prefixes=None):
        return [Device("LJJ-071B9F", "ADDR-1"), Device("LJJ-OTHER", "ADDR-2")]

    monkeypatch.setattr(cli, "scan", two_devices)
    assert cli.main(["belt-test", "--real", "--index", "1", "--hold", "0"]) == 0
    assert real.links == ["ADDR-2"] and "Treadmill: LJJ-OTHER (ADDR-2)." in capsys.readouterr().out


def test_real_confirmation_shows_the_speed_that_will_be_sent(real, tmp_path, capsys):
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 5\n")
    real.answer = ""
    assert cli.main([*ARGV, "--speed", "12"]) == 1
    out = capsys.readouterr().out
    assert "Speed 5 km/h for 0 s; the cap is 5 km/h." in out and "12" not in out


@pytest.mark.parametrize(
    "answer", ["", "y", cli.CONFIRMATION.upper(), cli.CONFIRMATION + " ", EOFError(), KeyboardInterrupt()]
)
def test_real_unconfirmed(real, tmp_path, capsys, answer):
    real.answer = answer
    assert cli.main(ARGV) == 1
    assert real.links == [] and "Did not connect" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("stdin, stdout", [(True, False), (False, True), (False, False)])
def test_real_without_a_terminal(real, monkeypatch, capsys, stdin, stdout):
    monkeypatch.setattr(cli, "_at_a_terminal", real.terminal_check)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: stdin))
    monkeypatch.setattr(sys.stdout, "isatty", lambda: stdout, raising=False)
    assert cli.main(ARGV) == 1
    assert real.links == [] and real.scans == [] and not real.asked
    assert "interactive terminal" in capsys.readouterr().out


def test_real_checks_limits_before_scanning(real):
    assert cli.main([*ARGV, "--speed", "0.9"]) == 1
    assert real.scans == [] and real.links == []


def test_real_device_not_found(real, capsys):
    assert cli.main(["belt-test", "--real", "--name", "other"]) == 1
    assert cli.NOT_FOUND in capsys.readouterr().out and real.links == []
