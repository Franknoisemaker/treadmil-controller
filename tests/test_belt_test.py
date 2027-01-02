"""The whole test, from the command line down, on simulated or stand-in links."""

import asyncio
import contextlib
import functools
import os
import signal
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from treadmill import belt_test, cli, fitshow, session, terminal
from treadmill.control import OFFER_STANDSTILL, Controller
from treadmill.devices import Device
from treadmill.fitshow import QUESTIONS, RANGE_QUESTION, START, STATUS_QUESTION, STOP
from treadmill.recording import load_recording, replay, speed_changes
from treadmill.simulator import SPEED, SimulatedTreadmill, key_of

FAST = dict(
    write_timeout=0.1, question_timeout=0.1, answer_timeout=1, state_timeout=1, learn_interval=0.05,
    speed_timeout=0.3, poll_interval=0.02, fresh_for=1, stop_try_timeout=1, retry_delay=0.005,
    plug_interval=5, watch_time=0.05, unwind_timeout=0.05, stop_grace=0.1,
)
# For a treadmill whose Stop is never confirmed; the owner pulls the plug in the end.
UNPLUG = dict(plug_interval=0.1, stop_try_timeout=0.02)
STARTS, STOPS = START.hex(" "), STOP.hex(" ")


def speed(steps):
    return fitshow.target_speed(steps).hex(" ")


def status(state):
    return fitshow.encode_frame(bytes([0x51, state]))


def rehearse(tmp_path, *, speed=1.6, hold=0.03, cap=10.0, timeouts={}, sim=None, unplug=1, base=FAST, running=0.5,
             **faults):
    """Returns (exit code, simulator, recording entries).

    The owner pulls the plug at the `unplug`-th advice to do so. `running` is how long
    the short test waits for the belt to run.
    """
    sim = sim or SimulatedTreadmill(**{"tick": 0.01, "latency": 0.002, **faults})
    real_print, advice = belt_test._print, []

    def watched_print(text):
        real_print(text)
        if text == session.PULL_THE_PLUG:
            advice.append(text)
            if len(advice) == unplug and sim.connected:
                sim._ticker.get_loop().call_soon_threadsafe(sim.drop)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(belt_test, "_print", watched_print)
        m.setattr(belt_test, "RUNNING_TIMEOUT", running)
        code = belt_test.run(sim, speed=speed, hold=hold, cap=cap, recordings=tmp_path, **{**base, **timeouts})
    (path,) = tmp_path.glob("*.jsonl")
    entries = load_recording(path)
    check_frames(sim, entries)
    return code, sim, entries


def commands(entries):
    return [e["bytes"] for e in entries if e["kind"] == "command"]


def check_frames(sim, entries):
    """Whatever happened: intact FitShow frames only, on fff2, and all of them recorded."""
    assert all(fitshow.decode_frame(w) and (w in (START, STOP, *QUESTIONS) or key_of(w) == SPEED)
               for w in sim.writes)
    sent = [e for e in entries if e["kind"] in ("command", "question")]
    if entries[-1]["kind"] == "end":
        assert [bytes.fromhex(e["bytes"]) for e in sent] == sim.writes
    assert {e["channel"] for e in sent} <= {"fff2"}
    assert all((bytes.fromhex(e["bytes"]) in QUESTIONS) == (e["kind"] == "question") for e in sent)
    assert "2ad9" not in {e.get("channel") for e in entries}


def check_recording(entries):
    assert entries[0]["kind"] == "run" and entries[0]["simulated"] is True
    assert entries[-1]["kind"] == "end" and all(e["t"] for e in entries)
    assert replay(entries).readings().items() <= entries[-1].items()
    first_stop = [e for e in entries if e.get("bytes") == STOPS and e["kind"] == "command"][:1]
    assert all(e["since_stop_ms"] >= 0 for e in first_stop)


def test_rehearsal(tmp_path, capsys):
    code, sim, entries = rehearse(tmp_path, stopping=5)  # long enough to be seen
    out = capsys.readouterr().out
    assert code == 0
    assert out.startswith("SIMULATED")
    assert commands(entries) == [STARTS, speed(10), STOPS]
    for name in ("start", "set speed 1.61 km/h, 1 mph", "stop"):
        assert f"-> {name}  (" in out
    assert "State after 'start': running" in out and "State after 'set speed 1.61 km/h, 1 mph': running" in out
    assert "   2acd  set to 1.6 km/h" in out and "set to 1.0" not in out
    assert out.index("Stop seems to have worked") < out.index("Stopped: ") < out.index("The belt test is complete.")
    check_recording(entries)
    # Echoes, states and the range, in raw bytes; the unit; the speeds.
    answers = [e["bytes"] for e in entries if e["kind"] == "answer" and e["channel"] == "fff1"]
    assert {STARTS, speed(10), STOPS, "02 51 00 51 03", "02 51 03 52 03", "02 51 04 55 03"} < set(answers)
    assert [(e["unit"], e["bytes"]) for e in entries if e["kind"] == "unit"] == [("mph", "02 50 02 64 0a 00 3c 03")]
    assert any(e["bytes"].startswith("84 05 64 00") for e in entries if e.get("channel") == "2acd")
    end = entries[-1]
    assert (end["stop_confirmed"], end["state"], end["fitshow_state"], end["unit"]) == (True, "idle", "ended", "mph")


def test_the_belt_moves_at_the_speed_asked_for(tmp_path):
    code, _, entries = rehearse(tmp_path, speed=3.2, hold=0.3)
    assert code == 0 and commands(entries)[1] == speed(20) and entries[-1]["unit"] == "mph"
    before_stop = entries[: next(i for i, e in enumerate(entries) if e["kind"] == "command" and e["bytes"] == STOPS)]
    last = [e["bytes"] for e in before_stop if e.get("channel") == "2acd"][-1]
    assert last.startswith("84 05 c8 00")  # raw in the recording: 2 mph


def test_the_short_test_runs_at_its_speed_although_the_countdown_drops_speeds(tmp_path):
    code, _, entries = rehearse(tmp_path, speed=3.2, hold=0.3, running=15, **cli.LIKE_REAL)
    assert code == 0 and commands(entries) == [STARTS, speed(20), STOPS]
    running = next(i for i, e in enumerate(entries) if e.get("bytes", "").startswith("02 51 03"))
    assert running < next(i for i, e in enumerate(entries) if e.get("bytes") == speed(20))
    (change,) = speed_changes(entries)
    assert round(change.kmh, 1) == 3.2 and change.kept


@pytest.mark.parametrize("long, faults", [(False, {}), (True, {}), (False, dict(ignores_stop=3)), (False, dict(drops_after=3))])
def test_the_mac_and_its_screen_are_kept_awake_until_disconnected(tmp_path, monkeypatch, long, faults):
    log = []

    class Logs(SimulatedTreadmill):
        async def connect(self, on_drop):
            log.append("connect")
            await super().connect(on_drop)

        async def close(self):
            await super().close()
            log.append("close")

    @contextlib.contextmanager
    def keep_awake(_say):
        log.append("awake")
        yield
        log.append("may sleep")

    monkeypatch.setattr(session, "keep_awake", keep_awake)
    _, _, entries = rehearse(tmp_path, sim=Logs(tick=0.01, latency=0.002, **faults), hold=0.1,
                             timeouts={"stop_try_timeout": 0.05, "long": long})
    assert STOPS in commands(entries) and log == ["awake", "connect", "close", "may sleep"]


def test_space_stops_a_belt_test(tmp_path, monkeypatch):
    sim = SimulatedTreadmill(tick=0.01, latency=0.002)

    @contextlib.contextmanager
    def keyboard(on_key):
        def press():
            end = time.monotonic() + 5
            while len(sim.commands) < 2 and time.monotonic() < end:
                time.sleep(0.001)
            on_key(" ", time.monotonic())

        thread = threading.Thread(target=press)
        thread.start()
        yield True
        thread.join()

    monkeypatch.setattr(terminal, "can_read_keys", lambda: True)
    monkeypatch.setattr(terminal, "Keyboard", keyboard)
    code, _, entries = rehearse(tmp_path, sim=sim, hold=10)
    assert code == 0 and commands(entries) == [STARTS, speed(10), STOPS]
    assert entries[-1]["outcome"] == "you stopped it"


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_belt_test_goes_on_without_a_working_keyboard(tmp_path, capsys, monkeypatch, confirmed):
    monkeypatch.setattr(terminal, "can_read_keys", lambda: True)
    monkeypatch.setattr(terminal, "Keyboard", lambda on_key: contextlib.nullcontext(False))
    if confirmed:
        code, _, entries = rehearse(tmp_path)
        assert code == 0 and commands(entries) == [STARTS, speed(10), STOPS]
    else:
        code, _, _ = rehearse(tmp_path, stopping=float("inf"), timeouts=UNPLUG)
        out = capsys.readouterr().out
        assert code == 1 and session.PULL_THE_PLUG in out and OFFER_STANDSTILL not in out  # no dead key


class IgnoresStart(SimulatedTreadmill):
    def _obey(self, data):
        if data != START:
            super()._obey(data)


@pytest.mark.parametrize("long", [False, True])
def test_a_treadmill_that_ignores_start_shows_nothing(tmp_path, capsys, long):
    code, _, entries = rehearse(tmp_path, sim=IgnoresStart(tick=0.01, latency=0.002), timeouts={"long": long})
    out = capsys.readouterr().out
    assert code == 1 and entries[-1]["exit"] == 1 and "is complete" not in out
    if long:
        assert "neither that start works nor that Stop does" in out
        assert entries[-1]["outcome"] == session.NEVER_ACTIVE
    else:  # it waits for a running belt before it sends its speed
        assert commands(entries) == [STARTS, STOPS]
        assert "did not report running within 0.5 s after start" in entries[-1]["outcome"]


def test_ctrl_c_on_a_treadmill_that_ignores_start_keeps_its_exit_code(tmp_path):
    sim = IgnoresStart(tick=0.01, latency=0.002)
    thread = signal_when(lambda: len(sim.commands) == 1, [signal.SIGINT])
    code, _, entries = rehearse(tmp_path, sim=sim, hold=30, running=15)
    thread.join()
    assert code == 0 and entries[-1]["outcome"] == "you stopped it"


@pytest.mark.parametrize("cap, written, kmh", [(10, 62, "9.98"), (5, 31, "4.99")])
def test_over_cap_request(tmp_path, capsys, cap, written, kmh):
    code, _, entries = rehearse(tmp_path, speed=12, cap=cap)
    assert code == 0 and commands(entries)[1] == speed(written)
    assert f"lowered from 12 to {kmh} km/h: the cap is {cap} km/h" in capsys.readouterr().out


@pytest.mark.parametrize(
    "faults, says",
    [
        ({"range_answer": bytes.fromhex("5002500500")}, "(02 50 02 50 05 00 07 03) is not the known one"),
        ({"range_answer": bytes.fromhex("50023e0601")}, "is not the known one"),
        ({"range_answer": bytes.fromhex("5002640a")}, "cannot be read"),
        ({"range_answer": None}, "did not say its speed range"),
        ({"state": 0x05}, "reports: error"), ({"state": 0x06}, "reports: stopped by the safety key"),
        ({"state": 0x03}, "reports: running"), ({"state": 0x0A}, "reports: paused"),
        ({"silent": {STATUS_QUESTION}}, "did not report its state"),
        ({"speed": 300, "slows_by": 0}, "already be moving"), ({"tick": 60}, "does not report the speed it is set to"),
    ],
)
@pytest.mark.parametrize("long", [False, True])
def test_no_start_when_the_treadmill_does_not_allow_it(tmp_path, capsys, faults, says, long):
    sim = SimulatedTreadmill(**{"tick": 0.01, "latency": 0.002, **faults})
    code, sim, entries = rehearse(tmp_path, timeouts={"long": long}, sim=sim)
    out = capsys.readouterr().out
    assert code == 1 and says in out and "Start was not sent" in out
    assert session.NEVER_STARTED in out and "pull the power plug" in session.NEVER_STARTED
    assert sim.commands == [] and says in entries[-1]["outcome"]
    check_recording(entries)


@pytest.mark.parametrize("fault, key, name", [("write_errors", START, "start"), ("hangs", SPEED, "set speed 1.61 km/h, 1 mph")])
def test_failures_name_the_command_and_stop(tmp_path, capsys, fault, key, name):
    code, sim, entries = rehearse(tmp_path, **{fault: {key: 9}})
    out = capsys.readouterr().out
    says = f"the command '{name}' could not be written"
    assert code == 1 and says in out and session.PULL_THE_PLUG not in out
    assert sim.commands.count(STOP) == 1 and [key_of(c) for c in sim.commands].count(key) == 1
    assert says in entries[-1]["outcome"] and entries[-1]["stop_confirmed"] is True
    check_recording(entries)


@pytest.mark.parametrize(
    "faults",
    [
        {"write_errors": {STOP: 999}}, {"hangs": {STOP: 999}}, {"ignores_stop": 999},
        {"quiet_on_stop": {"state"}},
        {"countdown": 999, "countdown_ignores_stop": True}, {"drop_on": SPEED}, {"drop_on": STOP},
    ],
)
def test_unconfirmed_stop_says_pull_the_plug(tmp_path, capsys, faults):
    unplug = 1 if "drop_on" in faults else 2
    code, sim, entries = rehearse(tmp_path, unplug=unplug, timeouts=UNPLUG, **faults)
    out = capsys.readouterr().out
    assert code == 1 and out.count(session.PULL_THE_PLUG) == (1 if "drop_on" in faults else 3)
    assert "Stopped" not in out and "seems to have worked" not in out
    assert ("Pulling the plug also ends the app" in out) == ("drop_on" not in faults)
    assert STOP in sim.writes and entries[-1]["stop_confirmed"] is False
    assert entries[-1]["outcome"] != "completed"
    check_recording(entries)


def test_a_countdown_that_outlives_the_first_stops(tmp_path, capsys):
    sim = SimulatedTreadmill(tick=0.01, latency=0.002, countdown=40, countdown_ignores_stop=True)
    thread = signal_when(lambda: sim.counting, [signal.SIGINT])
    code, _, _ = rehearse(tmp_path, sim=sim, running=15, timeouts={"stop_try_timeout": 0.03})
    thread.join()
    out = capsys.readouterr().out
    assert code == 0 and sim.commands.count(STOP) > 1
    said = out.index("Stop seems to have worked")
    assert "start countdown" not in out[said:] and "Stopped" not in out[:said]


def test_a_stop_confirmed_too_late_exits_1(tmp_path, capsys):
    code, _, entries = rehearse(
        tmp_path, unplug=99, ignores_stop=10, timeouts={"plug_interval": 0.05, "stop_try_timeout": 0.02}
    )
    out = capsys.readouterr().out
    assert code == 1 and entries[-1]["stop_confirmed"] is True and "not confirmed within" in entries[-1]["outcome"]
    assert out.index(session.PULL_THE_PLUG) < out.index("Stopped: ") and "counts as a failure" in out


def test_ctrl_c_with_a_stop_confirmed_too_late_exits_1(tmp_path):
    sim = SimulatedTreadmill(tick=0.01, latency=0.002, ignores_stop=10)
    thread = signal_when(lambda: sim.speed > 0, [signal.SIGINT])
    code, _, entries = rehearse(
        tmp_path, sim=sim, hold=30, unplug=99, timeouts={"plug_interval": 0.05, "stop_try_timeout": 0.02}
    )
    thread.join()
    end = entries[-1]
    assert code == 1 and end["exit"] == 1 and end["outcome"] == "you stopped it"
    assert end["stop_confirmed"] is True and "not confirmed within" in end["stop_trouble"]


def test_a_belt_that_moves_again_exits_1(tmp_path, capsys):
    code, sim, entries = rehearse(tmp_path, unplug=99, moves_after_stop=8, timeouts={"watch_time": 0.4})
    out = capsys.readouterr().out
    assert code == 1 and sim.commands.count(STOP) == 2 and entries[-1]["stop_confirmed"] is True
    assert out.index("seems to have worked") < out.index(session.PULL_THE_PLUG) < out.index("Stopped: ")
    assert len([e for e in entries if "since_stop_ms" in e]) == 2


def test_a_belt_that_is_too_fast(tmp_path, capsys):
    code, _, entries = rehearse(tmp_path, hold=30, speed_factor=1.6, timeouts={"too_fast_time": 0.05})
    out = capsys.readouterr().out
    assert code == 1 and commands(entries) == [STARTS, speed(10), STOPS]
    assert "the treadmill is set to 2.6 km/h, but 1.6 km/h was asked for" in out and entries[-1]["stop_confirmed"] is True


def test_plug_warning_survives_a_closed_output(tmp_path, monkeypatch, capsys):
    def closed(_text):
        raise BrokenPipeError

    with monkeypatch.context() as m:
        m.setattr(sys, "stdout", SimpleNamespace(write=closed, flush=lambda: None))
        code, _, _ = rehearse(tmp_path, ignores_stop=999, timeouts=UNPLUG)
    assert code == 1 and session.PULL_THE_PLUG in capsys.readouterr().err


def test_unexpected_error_after_start_still_stops(tmp_path, monkeypatch, capsys):
    async def broken(_self, _kmh):
        raise RuntimeError("a bug")

    monkeypatch.setattr(belt_test.Controller, "set_speed", broken)
    code, sim, entries = rehearse(tmp_path)
    assert code == 1 and sim.commands == [START, STOP]
    assert "RuntimeError: a bug" in capsys.readouterr().out
    assert entries[-1]["stop_confirmed"] is True


def test_cancelling_the_test_during_the_hold_still_stops():
    sim = SimulatedTreadmill(tick=0.01, latency=0.002)
    entries = []

    async def main():
        test = asyncio.create_task(
            belt_test.run_test(sim, speed=1.6, hold=30, cap=10.0, say=lambda text: None,
                               record=lambda kind, *a, **extra: entries.append((kind, extra)), **FAST)
        )
        async with asyncio.timeout(5):
            while not sim.speed:
                await asyncio.sleep(0.001)
        test.cancel()
        with pytest.raises(asyncio.CancelledError):
            await test

    asyncio.run(main())
    assert sim.commands[-1] == STOP and not sim.running
    kind, end = entries[-1]
    assert kind == "end" and end["stop_confirmed"] and end["outcome"] == "the app was cancelled"


@pytest.mark.parametrize("missing, named", [({"1826"}, ["1826", "2acd"]), ({"2acd"}, ["2acd"]),
                                            ({"fff0"}, ["fff0"]), ({"fff1"}, ["fff1"]),
                                            ({"fff2", "2acd"}, ["fff2", "2acd"])])
def test_missing_channels(tmp_path, capsys, missing, named):
    code, sim, _ = rehearse(tmp_path, missing=missing)
    out = capsys.readouterr().out
    assert code == 1 and sim.writes == [] and all(n in out for n in named)


def test_missing_state_channels_are_no_obstacle(tmp_path):
    assert rehearse(tmp_path, missing={"2ad3", "2ada"})[0] == 0


def test_a_simulated_drop_ends_a_belt_test(tmp_path, capsys):
    code, sim, entries = rehearse(tmp_path, hold=30, running=15, **cli.SIMULATED["link-drops"])
    out = capsys.readouterr().out
    assert code == 1 and "connection dropped" in out and session.PULL_THE_PLUG in out and "reconnect" not in out
    assert [e["kind"] for e in entries].count("disconnect") == 1 and sim._connection == 1


def test_losing_the_treadmill_during_the_hold(tmp_path, capsys):
    class Fails(SimulatedTreadmill):
        def data_frame(self):
            if self.speed:  # moving, so the hold is under way
                asyncio.get_running_loop().call_soon(self.drop)
            return super().data_frame()

    began = time.monotonic()
    code, sim, entries = rehearse(tmp_path, sim=Fails(tick=0.05, latency=0.002), hold=30)
    assert time.monotonic() - began < 10  # did not sit out the hold
    out = capsys.readouterr().out
    assert code == 1 and "connection dropped" in out and sim.writes[-1] == STOP
    assert session.PULL_THE_PLUG in out
    check_recording(entries)


@pytest.mark.parametrize("channel, required", [("fff1", True), ("2acd", True), ("2ad3", False), ("2ada", False)])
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


@pytest.mark.parametrize("faults, expected", [({}, 0), ({"write_errors": {SPEED: 1}}, 1)])
def test_hanging_disconnect(tmp_path, monkeypatch, capsys, faults, expected):
    class NeverCloses(SimulatedTreadmill):
        async def close(self):
            await asyncio.sleep(30)

    monkeypatch.setattr(session, "CLOSE_TIMEOUT", 0.05)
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
    before = [signal.getsignal(s) for s in session.STOP_SIGNALS]
    sim = SimulatedTreadmill(tick=0.05, latency=0.002)
    thread = signal_when(lambda: sim.speed > 0, signums)
    code, _, entries = rehearse(tmp_path, sim=sim, hold=30, timeouts={"stop_try_timeout": 2, "watch_time": 0.2})
    thread.join()
    assert code == 0
    sent = commands(entries)
    assert sent[:3] == [STARTS, speed(10), STOPS] and set(sent[2:]) == {STOPS}
    assert len(signums) > 1 or len(sent) == 3
    delays = [e["since_stop_ms"] for e in entries if e["kind"] == "command" and e["bytes"] == STOPS]
    assert all(0 <= d < 500 for d in delays)
    assert [signal.getsignal(s) for s in session.STOP_SIGNALS] == before


class ActsDuringHold(SimulatedTreadmill):
    """Calls `act(self)` on the event loop once, during the hold."""

    act = None
    frames = 0

    def data_frame(self):
        self.frames += len(self.commands) == 2 and self.speed > 0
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
    assert next(e for e in entries if e.get("bytes") == STOPS)["since_stop_ms"] >= 200


@pytest.mark.parametrize(
    "channel, raw, state",
    [("2ada", b"\x03", "stopped by the safety key"), ("2ada", b"\x02\x01", "stopping"), ("2ada", b"\x02\x02", "paused"),
     ("fff1", status(0x05), "error"), ("fff1", status(0x00), "idle"), ("fff1", status(0x0A), "paused")],
)
def test_treadmill_ending_by_itself_ends_the_run(tmp_path, capsys, channel, raw, state):
    sim = ActsDuringHold(tick=0.01, latency=0.002)
    sim.act = lambda s: s.send(channel, raw)
    code, _, entries = rehearse(tmp_path, sim=sim, hold=3)
    assert code == 1 and commands(entries) == [STARTS, speed(10), STOPS]
    assert entries[-1]["outcome"].endswith(f": {state}")
    assert f"without a command from this app: {state}." in capsys.readouterr().out


def test_ctrl_c_during_stop_after_a_failure_still_exits_1(tmp_path):
    sim = SimulatedTreadmill(tick=0.05, latency=0.002, write_errors={SPEED: 1})
    thread = signal_when(lambda: STOP in sim.writes, [signal.SIGINT])
    code, _, entries = rehearse(tmp_path, sim=sim, timeouts={"stop_try_timeout": 2, "watch_time": 0.2})
    thread.join()
    assert code == 1 and "could not be written" in entries[-1]["outcome"]
    assert sim.writes.count(STOP) == 1 and entries[-1]["stop_confirmed"] is True


@pytest.mark.parametrize("n, key", [(1, START), (2, SPEED)])
def test_ctrl_c_while_a_command_is_unanswered(tmp_path, n, key):
    sim = SimulatedTreadmill(tick=0.05, latency=0.002, silent={key})
    thread = signal_when(lambda: len(sim.commands) == n, [signal.SIGINT])
    code, _, entries = rehearse(tmp_path, sim=sim, timeouts={"answer_timeout": 5})
    thread.join()
    assert code == 0 and commands(entries)[n:] == [STOPS]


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


def test_ctrl_c_before_start_sends_no_command(tmp_path, capsys):
    sim = SimulatedTreadmill(tick=0.05, latency=0.002, range_answer=None)
    thread = signal_when(lambda: RANGE_QUESTION in sim.writes, [signal.SIGINT])
    code, _, _ = rehearse(tmp_path, sim=sim, timeouts={"learn_interval": 5})
    thread.join()
    out = capsys.readouterr().out
    assert code == 1 and sim.commands == [] and "before the belt was started" in out and "never started" in out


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
    assert code == 1 and sim.commands[-1] == STOP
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
    monkeypatch.setattr(belt_test, "Controller", functools.partial(Controller, **FAST))
    monkeypatch.chdir(tmp_path)
    return sims


def test_defaults(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(belt_test, "run", lambda link, **k: seen.update(k, link=link) or 0)
    assert cli.main(["belt-test"]) == 0
    assert isinstance(seen["link"], SimulatedTreadmill)
    assert (seen["speed"], seen["hold"], seen["cap"]) == (1.6, 20.0, 10.0)


def test_cli_run_with_config_cap(quick_cli, tmp_path):
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 5\n")
    assert cli.main(["belt-test", "--speed", "12", "--hold", "0"]) == 0
    assert quick_cli[0].commands[1] == fitshow.target_speed(31)
    assert len(list((tmp_path / "recordings").iterdir())) == 1


@pytest.mark.parametrize(
    "argv",
    [["--speed", "1.5"], ["--speed", "nan"], ["--speed", "2.25"], ["--hold", "-1"], ["--hold", "nan"],
     ["--hold", "inf"], ["--name", "LJJ-071B9F"], ["--index", "0"]],
)
def test_bad_request(quick_cli, tmp_path, capsys, argv):
    assert cli.main(["belt-test", *argv]) == 1
    assert "Nothing was sent" in capsys.readouterr().out
    assert quick_cli == [] and list(tmp_path.iterdir()) == []


SLOWEST = "the slowest speed is 1.6 km/h (1 mile per hour)"


def test_a_speed_or_cap_below_the_slowest_names_it(quick_cli, tmp_path, capsys):
    assert cli.main(["belt-test", "--speed", "1.5"]) == 1
    assert SLOWEST in capsys.readouterr().out and list(tmp_path.iterdir()) == []
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 1.6\n")
    assert cli.main(["belt-test"]) == 1
    out = capsys.readouterr().out
    assert SLOWEST in out and "Nothing was sent" in out
    assert quick_cli == [] and [p.name for p in tmp_path.iterdir()] == ["config.toml"]


def test_cli_without_a_speed_sends_1_mph(quick_cli):
    assert cli.main(["belt-test", "--hold", "0.1"]) == 0
    assert quick_cli[0].commands == [START, bytes.fromhex("0253020a005b03"), STOP]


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
    monkeypatch.setattr(belt_test, "Controller", functools.partial(Controller, **FAST))
    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(cli, "_at_a_terminal", lambda: True)
    return stage


ARGV = ["belt-test", "--real", "--name", "LJJ-071B9F", "--hold", "0"]
NEW_CONDITIONS = (
    "cannot notice a belt that runs too fast", "says it is set to", "If Bluetooth drops, the belt runs on",
    "Stop during the start countdown has never been tried", "It has stopped\n    the moving belt before",
    "measured only at\n    its slowest, 1.6 km/h",
)


def check_nothing_known_is_called_untried(text):
    """Only Stop during the countdown is still untried."""
    assert text.count("never") == 1 and "has not been tried" not in text and "nobody has tried" not in text
    assert "1.0 km/h" not in text and "1.5 km/h" not in text


def test_the_confirmation_text_has_not_changed():
    assert cli.CONFIRMATION == "the belt may move"


def test_real_confirmed(real, tmp_path, capsys):
    assert cli.main(ARGV) == 0
    out = capsys.readouterr().out
    assert real.links == ["ADDR-1"]
    for condition in ("beside the belt, not on it", "within arm's reach", "never been tried on this treadmill",
                      "Stop may not work", "The speed is 1.6 km/h", *NEW_CONDITIONS):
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


@pytest.mark.parametrize("cap, sent", [(5, "5.0"), (5.4, "5.3")])
def test_real_confirmation_shows_the_speed_that_will_be_sent(real, tmp_path, capsys, cap, sent):
    (tmp_path / "config.toml").write_text(f"[speed]\nmax_kmh = {cap}\n")
    real.answer = ""
    assert cli.main([*ARGV, "--speed", "12"]) == 1
    out = capsys.readouterr().out
    assert f"Speed {sent} km/h for 0 s; the cap is {cap} km/h." in out and "12" not in out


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
    assert cli.main([*ARGV, "--speed", "1.5"]) == 1
    assert real.scans == [] and real.links == []


def test_real_device_not_found(real, capsys):
    assert cli.main(["belt-test", "--real", "--name", "other"]) == 1
    assert cli.NOT_FOUND in capsys.readouterr().out and real.links == []


# --- the longer test ---

LONG = [STARTS, speed(15), speed(15), speed(12), STOPS]
STEPS = [
    "1: start", "2: ask for 2.4 km/h right after start", "3: ask for 2.4 km/h again",
    "4: ask for 2.0 km/h", "5: stop",
]


class FaultAt(SimulatedTreadmill):
    """Misbehaves from its `at`-th command on, but never towards Stop."""

    def __init__(self, at=0, fault=None, **kwargs):
        super().__init__(**{"tick": 0.01, "latency": 0.002, **kwargs})
        self.at, self.fault = at, fault
        self.frames = 0  # since the `at`-th command
        self.on_frame = None  # (n, what to call at the n-th of those)

    async def write(self, data):
        key = key_of(data)
        if data not in QUESTIONS and len(self.commands) + 1 == self.at and data != STOP:
            if self.fault == "silent":
                self.silent.add(key)
            elif self.fault:  # hangs, write_errors
                getattr(self, self.fault)[key] = 9
        await super().write(data)

    def data_frame(self):
        self.frames += len(self.commands) >= self.at
        if self.on_frame and self.frames == self.on_frame[0]:
            asyncio.get_running_loop().call_soon(self.on_frame[1])
        return super().data_frame()


def rehearse_long(tmp_path, *, hold=0.05, timeouts={}, **kwargs):
    # `rehearse` hands `timeouts` on to `belt_test.run`, which is where `long` belongs.
    return rehearse(tmp_path, hold=hold, timeouts={**timeouts, "long": True}, **kwargs)


def step_titles(entries):
    return [e["step"] for e in entries if e["kind"] == "step"]


def last_speeds(entries):
    """By step: the last speed reported before the next step began, in real km/h."""
    speeds, step = {}, None
    for e in entries:
        if e["kind"] == "step":
            step = e["step"]
        elif e["kind"] == "notification" and e["channel"] == "2acd" and step:
            raw = int.from_bytes(bytes.fromhex(e["bytes"])[2:4], "little")
            speeds[step] = round(raw / 100 * 1.609344, 1)
    return speeds


def test_longer_test(tmp_path, capsys):
    code, sim, entries = rehearse_long(tmp_path)
    out = capsys.readouterr().out
    assert code == 0
    assert commands(entries) == LONG
    assert step_titles(entries) == STEPS
    assert [e["step"] for e in entries if e["kind"] == "command"] == STEPS
    at = -1
    for title, name in zip(STEPS, ("start", "set speed 2.41 km/h, 1.5 mph", "set speed 2.41 km/h, 1.5 mph",
                                   "set speed 1.93 km/h, 1.2 mph", "stop")):
        for text in (f"Step {title[0]} of 5: {title[3:]}\n", f"-> {name}  (", f"State after '{name}': "):
            at = out.index(text, at + 1)
    assert out.count("Holding for") == 3
    assert entries[0]["test"] == "long"
    check_recording(entries)


def test_longer_test_holds_after_steps_2_to_4(tmp_path):
    from datetime import datetime

    _, _, entries = rehearse_long(tmp_path, hold=0.4)
    times = [datetime.fromisoformat(e["t"]) for e in entries if e["kind"] == "step"]
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
    assert gaps[0] < 0.39 and all(g >= 0.39 for g in gaps[1:])


@pytest.mark.parametrize(
    "simulate, first, second, slower",
    [(None, 2.4, 2.4, 1.9), ("countdown", 1.6, 2.4, 1.9), ("ignores-speed", 1.6, 1.6, 1.6)],
)
def test_recordings_tell_dropped_from_ignored(tmp_path, simulate, first, second, slower):
    code, _, entries = rehearse_long(tmp_path, hold=0.25, **cli.SIMULATED[simulate])
    speeds = last_speeds(entries)
    assert code == 0 and (speeds[STEPS[1]], speeds[STEPS[2]]) == (first, second)
    assert speeds[STEPS[3]] == slower
    assert [e["bytes"] for e in entries if e["kind"] == "answer"].count(speed(15)) == 2  # answered all the same


def test_longer_test_under_a_low_cap(tmp_path, capsys):
    code, _, entries = rehearse_long(tmp_path, cap=2.0)
    assert code == 0 and commands(entries)[1:4] == [speed(12)] * 3
    out = capsys.readouterr().out
    assert out.count("lowered from 2.4 to 1.93 km/h") == 2
    assert "Longer test: up to 2 km/h, cap 2 km/h" in out


@pytest.mark.parametrize("fault", ["hangs", "write_errors"])
@pytest.mark.parametrize("n, name", [(2, "set speed 2.41 km/h, 1.5 mph"), (3, "set speed 2.41 km/h, 1.5 mph"),
                                     (4, "set speed 1.93 km/h, 1.2 mph")])
def test_longer_test_ends_at_a_failure(tmp_path, capsys, n, name, fault):
    code, sim, entries = rehearse_long(tmp_path, sim=FaultAt(n, fault))
    out = capsys.readouterr().out
    assert code == 1 and f"'{name}' could not be written" in out and session.PULL_THE_PLUG not in out
    assert step_titles(entries) == STEPS[:n]
    assert commands(entries) == [*LONG[:n], STOPS]  # the failing one only once
    assert {e["step"] for e in entries if e["kind"] == "command" and e["bytes"] == STOPS} == {STEPS[n - 1]}
    assert entries[-1]["stop_confirmed"] is True
    check_recording(entries)


def test_longer_test_with_a_failure_and_no_stop_says_pull_the_plug(tmp_path, capsys):
    code, _, _ = rehearse_long(tmp_path, sim=FaultAt(4, "write_errors", ignores_stop=999), timeouts=UNPLUG)
    assert code == 1 and session.PULL_THE_PLUG in capsys.readouterr().out


def check_only_stop_after(entries, n):
    assert commands(entries)[:n] == LONG[:n]
    stops = [e for e in entries if e["kind"] == "command"][n:]
    assert stops and {e["bytes"] for e in stops} == {STOPS}
    assert 0 <= stops[0]["since_stop_ms"] < 500 and stops[0]["step"] == STEPS[n - 1]
    assert step_titles(entries) == STEPS[:n]
    assert entries[-1]["stop_confirmed"] is True


@pytest.mark.parametrize("fault", ["silent", "hangs"])  # unanswered, and mid-write
@pytest.mark.parametrize("n", range(1, 5))
def test_ctrl_c_while_a_step_waits_for_its_answer(tmp_path, n, fault):
    sim = FaultAt(n, fault)
    thread = signal_when(lambda: len(sim.commands) == n, [signal.SIGINT])
    code, _, entries = rehearse_long(tmp_path, sim=sim, timeouts={"write_timeout": 5, "answer_timeout": 5})
    thread.join()
    assert code == 0
    check_only_stop_after(entries, n)


@pytest.mark.parametrize("countdown", [0, 1000])
@pytest.mark.parametrize("n", range(2, 5))
def test_ctrl_c_during_a_steps_hold(tmp_path, n, countdown):
    sim = FaultAt(n, countdown=countdown)
    sim.on_frame = 5, lambda: os.kill(os.getpid(), signal.SIGINT)
    code, _, entries = rehearse_long(tmp_path, sim=sim, hold=0.3)
    assert code == 0
    check_only_stop_after(entries, n)


@pytest.mark.parametrize("then", [[], [b"\x00\x01"]])  # some may also say "idle"
@pytest.mark.parametrize("n", [2, 3, 4])
def test_longer_test_ends_after_a_pause_at_the_treadmill(tmp_path, capsys, n, then):
    def pause():
        sim.halt(0x0A)
        sim.send("2ada", b"\x02\x02")
        for data in then:
            sim.send("2ad3", data)

    sim = FaultAt(n)
    sim.on_frame = 5, pause
    code, _, entries = rehearse_long(tmp_path, sim=sim, hold=0.2)
    assert code == 1 and commands(entries) == [*LONG[:n], STOPS]
    assert step_titles(entries) == STEPS[:n] and entries[-1]["stop_confirmed"] is True
    assert "ended early: the treadmill reports, without a command from this app: paused." in capsys.readouterr().out


def test_ctrl_c_during_the_last_step_does_not_repeat_an_accepted_stop(tmp_path):
    sim = FaultAt(tick=0.05)
    thread = signal_when(lambda: STOP in sim.writes, [signal.SIGINT])
    code, _, entries = rehearse_long(tmp_path, sim=sim)
    thread.join()
    assert code == 0 and commands(entries) == LONG


@pytest.mark.parametrize("turns", range(8))
def test_no_step_begins_once_the_run_has_ended(tmp_path, monkeypatch, turns):
    """Stop is asked for a few turns of the event loop after an answer came in."""
    made, begun = [], []
    real_begin = belt_test._Steps.begin

    class Seen(belt_test.Controller):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

        def on_data(self, channel, data):
            super().on_data(channel, data)
            if data == START:  # its echo
                self.later(turns)

        def later(self, n):
            if n:
                asyncio.get_running_loop().call_soon(self.later, n - 1)
            else:
                self.owner_stop(time.monotonic())

    def begin(self, title):
        begun.append(made[0]._ended.is_set())
        real_begin(self, title)

    monkeypatch.setattr(belt_test, "Controller", Seen)
    monkeypatch.setattr(belt_test._Steps, "begin", begin)
    code, sim, _ = rehearse_long(tmp_path)
    assert code == 0 and not any(begun) and sim.commands == [START, STOP]


def test_the_short_tests_recording_has_no_steps(tmp_path):
    _, _, entries = rehearse(tmp_path)
    assert not any("step" in e for e in entries) and "test" not in entries[0]
    assert entries[0]["speed_kmh"] == 1.6


@pytest.fixture
def no_hold(monkeypatch):
    monkeypatch.setattr(belt_test, "LONG_HOLD", 0.0)


@pytest.mark.parametrize("simulate, made", [(None, (0, False)), ("countdown", (5, False)), ("ignores-speed", (0, True))])
def test_cli_long(monkeypatch, tmp_path, simulate, made):
    seen = {}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(belt_test, "run", lambda link, **k: seen.update(k, link=link) or 0)
    assert cli.main(["belt-test", "--long", *(["--simulate", simulate] if simulate else [])]) == 0
    assert seen["long"] is True and seen["hold"] == 15.0
    assert (seen["link"].countdown, seen["link"].ignores_speed) == made


def test_cli_long_runs(quick_cli, no_hold):
    assert cli.main(["belt-test", "--long"]) == 0
    assert [w.hex(" ") for w in quick_cli[0].commands] == LONG


@pytest.mark.parametrize("argv, named", [(["--long", "--speed", "1"], "--speed"), (["--long", "--hold", "20"], "--hold"),
                                         (["--simulate", "countdown", "--real"], "--simulate")])
def test_conflicting_options(real, tmp_path, capsys, argv, named):
    assert cli.main(["belt-test", *argv]) == 1
    out = capsys.readouterr().out
    assert named in out and "Nothing was sent" in out
    assert real.scans == [] and real.links == [] and list(tmp_path.iterdir()) == []


def test_four_ctrl_c_on_a_treadmill_that_a_repeated_stop_restarts(tmp_path, capsys):
    """The app's own timeouts and real seconds, except for the 10 s of rest at the end."""
    sim = SimulatedTreadmill(**cli.SIMULATED["stop-restarts"])
    done = []

    def press():
        end = time.monotonic() + 10
        while not (sim.running and len(sim.commands) == 2):
            if time.monotonic() > end:
                return  # the app may be gone, and then the signals would hit pytest
            time.sleep(0.01)
        for wait in (0.1, 0.8, 0.8, 0):  # as in the real run, and all while it is stopping or just ended
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(wait)
        done.append(True)

    seen = []
    real_send = sim.send
    sim.send = lambda channel, data: (seen.append((channel, data)), real_send(channel, data))
    thread = threading.Thread(target=press)
    thread.start()
    code, _, entries = rehearse(tmp_path, sim=sim, hold=30, base={"watch_time": 2}, running=15)
    thread.join()
    out = capsys.readouterr().out
    assert code == 0 and done and commands(entries) == [STARTS, speed(10), STOPS]
    assert seen.count(("2ada", b"\x04")) == 1 and seen.count(("2ad3", b"\x00\x0e")) == 1  # the start itself
    assert entries[-1]["stop_confirmed"] is True and entries[-1]["stop_trouble"] is None
    assert "Stop was accepted" in out and out.count("Stop is not sent again") >= 2
    assert out.index("Stopped: ") < out.index(session.CHECK_THE_BELT) < out.index("Recording:")
    assert "   2acd  set to 1.6 km/h" in out


def test_a_whole_restart_is_stopped_again_and_exits_1(tmp_path, capsys):
    class StoppedTwice(SimulatedTreadmill):
        """Gets one more Stop, not from the app, once the app was told that it is stopping."""

        provoked = False

        def _answer_to(self, data):
            answer = super()._answer_to(data)
            if answer == status(0x04) and not self.provoked:
                self.provoked = True
                asyncio.get_running_loop().call_later(3 * self.latency, self._obey, STOP)
            return answer

    sim = StoppedTwice(tick=0.05, latency=0.002, **cli.SIMULATED["stop-restarts"])
    code, _, entries = rehearse(tmp_path, sim=sim, hold=0.4, unplug=99)
    out = capsys.readouterr().out
    started = [e for e in entries if e.get("channel") == "2ada" and e["bytes"] == "04"]
    assert len(started) == 2  # by the app, and because of the extra Stop
    # One for the test's end, one for the new countdown, one for the new start.
    assert commands(entries) == [STARTS, speed(10), STOPS, STOPS, STOPS]
    assert out.index("Stop was accepted") < out.index(session.PULL_THE_PLUG) < out.index("Stopped: ")
    assert code == 1 and entries[-1]["exit"] == 1 and entries[-1]["stop_confirmed"] is True
    assert "after Stop was accepted, the treadmill reports: a start countdown" in entries[-1]["stop_trouble"]


@pytest.mark.parametrize("simulate, code", [("countdown", 0), ("unclear-unit", 1), ("no-unit", 1), ("too-fast", 1)])
def test_simulated_units_and_speeds(monkeypatch, tmp_path, simulate, code):
    sims = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(belt_test, "Controller", functools.partial(Controller, **FAST, too_fast_time=0.05))
    monkeypatch.setattr(
        cli, "SimulatedTreadmill",
        lambda **k: sims.append(SimulatedTreadmill(tick=0.01, latency=0.002, **k)) or sims[-1],
    )
    assert cli.main(["belt-test", "--hold", "0.3", "--simulate", simulate]) == code
    assert (START in sims[0].writes) == (simulate in ("countdown", "too-fast"))


@pytest.mark.parametrize("simulate, line", [("countdown", "SIMULATED treadmill (countdown): "),
                                            ("ignores-speed", "SIMULATED treadmill (ignores-speed): "),
                                            ("stop-restarts", "SIMULATED treadmill (stop-restarts): "),
                                            (None, "SIMULATED treadmill: ")])
def test_the_simulated_treadmill_is_named(monkeypatch, tmp_path, capsys, simulate, line):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(belt_test, "Controller", functools.partial(Controller, **FAST))
    monkeypatch.setattr(cli, "SimulatedTreadmill", lambda **k: SimulatedTreadmill(tick=0.01, latency=0.002, **k))
    assert cli.main(["belt-test", "--hold", "0", *(["--simulate", simulate] if simulate else [])]) == 0
    assert capsys.readouterr().out.startswith(line)
    (path,) = (tmp_path / "recordings").iterdir()
    first = load_recording(path)[0]
    assert first["simulate"] == simulate if simulate else "simulate" not in first


def test_real_short_prompt_keeps_its_own_safety_text(real, capsys):
    real.answer = ""
    assert cli.main(ARGV) == 1
    out = capsys.readouterr().out
    check_nothing_known_is_called_untried(out)
    assert "unless Stop from this app has already worked once" in out
    assert "its Stop worked" not in out
    assert all(c in out for c in NEW_CONDITIONS) and "Stop may not work" in out


LONG_ARGV = ["belt-test", "--real", "--long", "--name", "LJJ-071B9F"]


@pytest.mark.parametrize("cap, highest", [(10, "2.4"), (1.7, "1.6")])
def test_real_long_confirmed(real, no_hold, tmp_path, capsys, cap, highest):
    (tmp_path / "config.toml").write_text(f"[speed]\nmax_kmh = {cap}\n")
    assert cli.main(LONG_ARGV) == 0
    before, after = capsys.readouterr().out.split("REAL treadmill")
    assert f"The highest speed this test asks for is {highest} km/h; the cap is {cap} km/h." in before
    assert "You ran the short belt test first, at 1.6 km/h, and its Stop worked" in before
    assert all(c in before for c in NEW_CONDITIONS) and "Stop may not work" in before
    assert "beside the belt, not on it" in before and "within arm's reach" in before
    check_nothing_known_is_called_untried(before)
    assert "pause" not in before and "resume" not in before and "stands still" not in before
    assert "Stay off the belt until the test says it is\ncomplete" in before
    assert real.links == ["ADDR-1"] and "Step 5 of 5: stop" in after


@pytest.mark.parametrize(
    "answer", ["", "y", cli.CONFIRMATION.upper(), cli.CONFIRMATION + " ", EOFError(), KeyboardInterrupt()]
)
def test_real_long_unconfirmed(real, tmp_path, capsys, answer):
    real.answer = answer
    assert cli.main(LONG_ARGV) == 1
    assert real.links == [] and "Did not connect" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []
