"""The runs behind the window, without Qt: keys from any thread, leaving, and going again."""

import asyncio
import contextlib
import json
import threading
import time

import pytest

from treadmill import cli, fitshow, panel, terminal
from treadmill.control import CANNOT_STOP, ENDS_THE_CONNECTION, MAY_RESTART, NOT_CONFIRMED, OFFER_STANDSTILL
from treadmill.fitshow import QUESTIONS, START, STOP
from treadmill.panel import Panel
from treadmill.run import HOW_TO_GO_ON
from treadmill.simulator import NEVER, SimulatedTreadmill

FAST = dict(
    poll_interval=0.02, fresh_for=1, watch_time=0.1, plug_interval=0.4, try_timeout=0.15, too_fast_time=0.2,
    let_go_after=0.2, learn_interval=0.1, speed_timeout=0.3,
)


def speed(kmh):
    return fitshow.target_speed(round(kmh / 0.1609344))


def simulated(name=None, **faults):
    too_fast = cli._NOT_FOR_TOO_FAST if name == "too-fast" else {}
    return SimulatedTreadmill(
        **{**cli.LIKE_REAL, **cli.SIMULATED[name], **too_fast, "tick": 0.02, "latency": 0, **faults}
    )


def recordings(folder):
    return [[json.loads(line) for line in path.read_text().splitlines()]
            for path in sorted(folder.glob("run-*.jsonl"), key=lambda p: p.stat().st_ctime_ns)]


def commands(entries):
    return [bytes.fromhex(e["bytes"]) for e in entries if e["kind"] == "command"]


class Driven:
    """A panel under way, and all it said."""

    def __init__(self, folder, name=None, timeouts={}, link=None, **faults):
        self.folder, self.said = folder, []
        self.sim = link or simulated(name, **faults)
        self.panel = Panel(self.sim, cap=10.0, recordings=folder, simulate=name, **{**FAST, **timeouts})

    def until(self, condition, timeout=10):
        end = time.monotonic() + timeout
        while not condition():
            assert time.monotonic() < end, self.all()
            time.sleep(0.002)

    def all(self):
        self.said += self.panel.messages(10_000)
        return self.said

    def heard(self, text):
        return any(text in s for s in self.all())

    def press(self, key, at=None):
        self.panel.press(key, time.monotonic() if at is None else at)

    def leave(self):
        self.panel.leave(time.monotonic())

    @property
    def over(self):
        return self.panel.view().over

    def ready(self):
        self.until(lambda: self.heard("Ready"))

    def going(self):
        self.ready()
        self.press("s")
        self.until(lambda: self.heard("it reports running"))

    def drop(self):
        self.panel._loop.call_soon_threadsafe(self.sim.drop)
        self.until(lambda: self.panel.view().run.readings.lost)

    def code(self):
        assert self.panel.join(10), self.all()
        return self.panel.exit_code

    @property
    def last(self):
        return recordings(self.folder)[-1]


@pytest.fixture
def driven(tmp_path):
    made = []

    def make(name=None, **options):
        d = Driven(tmp_path / "recordings", name, **options)
        made.append(d)
        d.panel.start()
        return d

    yield make
    for d in made:
        d.leave()
        end = time.monotonic() + 10
        while not d.panel.join(0.05) and time.monotonic() < end:
            d.press("y")
        assert d.panel.done
    assert not [t for t in threading.enumerate() if t.name == "treadmill-runs"]


def test_a_whole_run(driven):
    d = driven()
    d.ready()
    v = d.panel.view()
    assert v.run.readings.state == "idle" and not v.run.started and not v.over and not v.can_go_again
    d.press("s"), d.press("u")
    d.until(lambda: d.panel.view().run.readings.waiting_kmh == 1.8)
    d.until(lambda: d.heard("took over 1.8"))
    d.press("u")
    d.until(lambda: d.heard("took over 2.0"))
    d.press("d")
    d.until(lambda: d.all().count("The treadmill took over 1.8 km/h: it is set to 1.8 km/h.") == 2)
    d.press(" ")
    d.until(lambda: d.over)
    v = d.panel.view()
    assert v.stop_confirmed and v.can_go_again and not v.leaving and d.heard("The run is complete.")
    assert d.heard("SIMULATED treadmill") and d.heard("Recording: ")
    assert d.sim.commands == [START, speed(1.8), speed(2.0), speed(1.8), STOP]
    assert d.last[0]["command"] == "window" and d.last[0]["simulated"] is True
    stop = [e for e in d.last if e["kind"] == "command"][-1]
    assert stop["since_stop_ms"] < 500
    d.leave()
    assert d.code() == 0


def whole_run(name, press, heard, over):
    """The owner's part of a run on any simulated treadmill."""

    def until(condition):
        end = time.monotonic() + 15
        while not condition():
            assert time.monotonic() < end
            time.sleep(0.002)

    def key(k):
        press(k, time.monotonic())

    until(lambda: heard("Ready") or heard("Start is not possible"))
    key("s")
    until(lambda: heard("it reports running") or heard("Start was not sent"))
    if name != "too-fast":  # that one is stopped by the app itself
        key("u")
        until(lambda: heard("took over 1.8") or heard("WARNING: 1.8") or (name in ("unclear-unit", "no-unit") and heard("1.8 km/h waits")))
        if name == "link-drops":
            until(lambda: heard("CONNECTION LOST"))
            key("r")
            until(lambda: heard("Could not reconnect"))
            key("r")
            until(lambda: heard("The belt is moving"))
        key(" ")
    until(lambda: over() or heard("press y"))
    if not over():
        key("y")
    until(over)


@pytest.mark.parametrize("name", list(cli.SIMULATED))
def test_every_simulation_runs_and_ends_as_in_the_terminal(driven, tmp_path, monkeypatch, name):
    faults = {"drops_after": 25} if name == "link-drops" else {}
    d = driven(name, **faults)
    whole_run(name, d.panel.press, d.heard, lambda: d.over)
    d.leave()
    window_code = d.code()

    said, keys = [], []

    @contextlib.contextmanager
    def keyboard(on_key):
        keys.append(on_key)
        yield True

    monkeypatch.setattr(terminal, "Keyboard", keyboard)
    monkeypatch.setattr(terminal.Screen, "write", lambda self, item: said.append(str(item)))
    codes = []
    sim = simulated(name, **faults)
    run = threading.Thread(target=lambda: codes.append(
        terminal.run(sim, cap=10.0, recordings=tmp_path / "terminal", simulate=name, **FAST)))
    run.start()
    whole_run(name, lambda k, at: keys[-1](k, at), lambda text: any(text in s for s in list(said)),
              lambda: not run.is_alive())
    assert d.sim.commands == sim.commands and sim.commands[-1] == STOP
    assert [window_code] == codes
    first, in_terminal = ({k: v for k, v in entries[0].items() if k not in ("t", "command")}
                          for entries in (d.last, recordings(tmp_path / "terminal")[-1]))
    assert first == in_terminal and first["cap_kmh"] == 10.0 and first.get("simulate") == name
    ours, theirs = d.last[-1], recordings(tmp_path / "terminal")[-1][-1]
    for field in ("stop", "stop_confirmed", "stop_confirmed_by", "exit"):
        assert ours[field] == theirs[field]
    assert ours["outcome"][:25] == theirs["outcome"][:25]  # the speed in it depends on the moment


# --- Stop without a connection ---


def test_stop_while_connecting_sends_nothing_and_says_so(driven):
    class Slow(SimulatedTreadmill):
        async def connect(self, on_drop):
            connecting.set()
            await asyncio.sleep(30)

    connecting = threading.Event()
    d = driven(link=Slow())
    assert connecting.wait(5) and d.panel.view().run.connecting
    d.press(" ")
    d.until(lambda: d.over)
    assert d.heard(panel.STOP_NOT_SENT) and not d.sim.writes
    assert d.panel.view().can_go_again and not d.panel.view().alert


def test_leaving_while_connecting_ends_at_once(driven):
    class Slow(SimulatedTreadmill):
        async def connect(self, on_drop):
            connecting.set()
            await asyncio.sleep(30)

    connecting = threading.Event()
    d = driven(link=Slow())
    assert connecting.wait(5) and d.panel.view().run.connecting
    began = time.monotonic()
    d.leave()
    assert d.code() == 0 and time.monotonic() - began < 3
    assert not d.sim.writes and d.last[-1]["exit"] == 0


def test_keys_between_runs_say_so_and_are_not_remembered(driven):
    d = driven()
    d.ready()
    d.press(" ")
    d.until(lambda: d.over)
    before = list(d.sim.writes)
    d.press(" ")
    assert d.all()[-1] == panel.STOP_NOT_SENT and "power plug" in panel.STOP_NOT_SENT
    for key in "sudry":
        d.press(key)
        assert d.all()[-1] == panel.NO_CONNECTION
    assert d.sim.writes == before
    d.said.clear()
    d.panel.new_run()
    d.ready()
    assert START not in d.sim.commands[1:] and not d.panel.view().run.started


def test_stop_while_the_connection_is_lost(driven):
    d = driven("link-drops")
    d.going()
    d.until(lambda: d.panel.view().run.readings.lost)
    n = len(d.sim.writes)
    d.press(" ")
    d.until(lambda: d.heard("Stop cannot be sent"))
    assert CANNOT_STOP in d.panel.view().alert and len(d.sim.writes) == n
    d.leave()  # ends, and nothing is sent
    assert d.code() == 1 and len(d.sim.writes) == n
    assert any("PULL THE POWER PLUG" in text for text in d.panel.farewell())


def test_a_late_start_or_faster_is_not_carried_out(driven):
    d = driven("stays-stopping", timeouts={"plug_interval": 2})  # each new offer makes earlier presses too early
    d.ready()
    late = lambda: time.monotonic() - 1.5
    d.press("s", late()), d.press("u", late())
    assert d.all()[-2:] == [panel.TOO_LATE] * 2
    d.press("s", time.monotonic() - 0.5)
    d.until(lambda: d.heard("it reports running"))
    d.press("u")
    d.until(lambda: d.heard("took over 1.8"))
    d.press("d", late())
    d.until(lambda: d.heard("took over 1.6"))
    d.press("r", late())
    d.until(lambda: d.heard("nothing to reconnect"))
    d.press(" ", late())
    d.until(lambda: d.panel.view().run.readings.can_confirm)
    time.sleep(1.1)
    d.press("y", time.monotonic() - 1.05)
    d.until(lambda: d.over)
    assert d.sim.commands == [START, speed(1.8), speed(1.6), STOP]
    assert d.all().count(panel.TOO_LATE) == 2


# --- what the messages say ---


def test_messages_are_true_in_a_window(driven):
    assert panel.in_a_window(HOW_TO_GO_ON) == "Press r to reconnect, or close the window to leave."
    assert panel.in_a_window(ENDS_THE_CONNECTION) == (
        "Pulling the plug also drops the connection; closing the window then leaves the app."
    )
    assert panel.in_a_window(OFFER_STANDSTILL) == (
        "Look at the belt. If it stands still, press y: the run then ends and sends nothing more."
    )
    d = driven("stays-stopping")
    d.going()
    d.press(" ")
    d.until(lambda: d.heard("the run then ends"))
    d.press("y")
    d.until(lambda: d.over)
    d.panel.new_run()
    d.until(lambda: d.heard(MAY_RESTART + ", and"))
    assert next(t for t in d.all() if t.startswith(MAY_RESTART + ", and")) == (
        f"{MAY_RESTART}, and it is sent if you press Space. Closing the window sends it only if this run started the "
        "belt. To leave without it then, pull the power plug: the connection then drops, and closing the window only "
        "leaves the app."
    )
    d.drop()
    assert d.heard("or close the window to leave") and not d.heard("Ctrl-C")


# --- leaving ---


def test_leaving_before_start_sends_no_command(driven):
    d = driven()
    d.ready()
    d.leave()
    assert d.code() == 0 and d.sim.commands == []
    assert d.last[-1]["exit"] == 0 and d.last[-1]["stop"] == "not sent"


def test_leaving_at_once_does_not_connect(tmp_path):
    for start_first in (False, True):
        d = Driven(tmp_path / str(start_first))
        if start_first:  # once the run is made, but before it connects
            launch = panel.session.launch

            def late(main, **how):
                d.leave()
                return launch(main, **how)

            with pytest.MonkeyPatch.context() as m:
                m.setattr(panel.session, "launch", late)
                d.panel.start()
                assert d.code() == 0
            assert d.last[-1]["kind"] == "end"
        else:
            d.leave()
            d.panel.start()
            assert d.code() == 0 and not (tmp_path / "False").exists()
        assert d.sim.writes == [] and not d.sim.connected and d.sim._connection == 0


def test_leaving_after_start_stops_first(driven):
    d = driven()
    d.going()
    d.press("u")
    d.leave()
    assert d.panel.view().leaving
    assert d.code() == 0
    assert d.sim.commands[0] == START and d.sim.commands[-1] == STOP and d.sim.commands.count(STOP) == 1
    assert "The run is complete." in d.panel.farewell()


def test_leaving_again_sends_stop_again(driven):
    d = driven(ignores_stop=1, timeouts={"stop_try_timeout": 8, "plug_interval": 8, "stop_grace": 0.05})
    d.going()
    d.leave()
    d.until(lambda: d.sim.commands.count(STOP) == 1)
    time.sleep(0.1)
    began = time.monotonic()
    d.leave()
    d.until(lambda: d.sim.commands.count(STOP) == 2)
    assert time.monotonic() - began < 2
    d.code()


def test_a_stop_before_start_is_followed_to_its_end_too(driven):
    d = driven(stopping=8, state=fitshow.RUNNING)
    d.until(lambda: d.heard("Start is not possible"))
    d.press(" ")
    d.until(lambda: STOP in d.sim.commands)
    d.leave()
    assert d.code() == 0 and d.sim.commands == [STOP] and d.last[-1]["stop_confirmed"] is True


def test_leaving_never_lets_go_of_a_treadmill_that_stays_on_stopping(driven):
    d = driven("stays-stopping")
    d.going()
    d.leave()
    d.until(lambda: d.panel.view().run.readings.can_confirm)
    assert d.panel.view().alert == NOT_CONFIRMED
    time.sleep(3 * FAST["let_go_after"])
    assert not d.panel.done and not d.over
    d.press("y", time.monotonic() - 5)  # pressed before the app asked
    time.sleep(0.05)
    assert not d.panel.done
    d.press("y")
    assert d.code() == 1 and d.sim.commands == [START, STOP]
    assert d.last[-1]["stop_confirmed_by"] == "owner"


def test_a_drop_while_leaving_ends_everything(driven):
    d = driven(stopping=NEVER)
    d.going()
    d.leave()
    d.until(lambda: STOP in d.sim.commands)
    d.panel._loop.call_soon_threadsafe(d.sim.drop)
    assert d.code() == 1
    assert any("PULL THE POWER PLUG NOW" in text for text in d.panel.farewell())


def test_a_stop_that_was_never_confirmed_is_not_a_run_closed_unstarted(driven):
    d = driven(state=fitshow.RUNNING, stopping=NEVER)
    d.until(lambda: d.heard("Start is not possible"))
    d.press(" ")
    d.until(lambda: d.heard("Stop was accepted"))
    d.drop()
    d.press("r")
    d.until(lambda: d.heard(MAY_RESTART + ", and it is sent"))
    d.leave()
    assert d.code() == 1 and d.sim.commands == [STOP]
    v = d.panel.view()
    assert d.last[-1]["exit"] == 1 and not v.stop_confirmed and CANNOT_STOP in v.alert


def test_leaving_after_a_reconnect_stops_what_this_run_started(driven):
    d = driven(stopping=NEVER)
    d.going()
    d.press(" ")
    d.until(lambda: d.heard("Stop was accepted"))
    d.drop()
    d.press("r")
    d.until(lambda: d.heard(MAY_RESTART + ", and it is sent"))
    d.leave()
    d.until(lambda: d.sim.commands == [START, STOP, STOP])


def test_leaving_during_an_attempt_to_reconnect(driven):
    class Hangs(SimulatedTreadmill):
        async def connect(self, on_drop):
            if self._connection:
                await asyncio.sleep(60)
            await super().connect(on_drop)

    d = driven(link=Hangs(tick=0.02, latency=0, **cli.LIKE_REAL))
    d.ready()
    d.drop()
    d.press("r")
    d.until(lambda: d.panel.view().run.readings.reconnecting)
    time.sleep(0.05)
    n, began = len(d.sim.writes), time.monotonic()
    d.leave()
    assert d.code() == 1 and time.monotonic() - began < 3
    assert len(d.sim.writes) == n and d.sim.commands == []


def test_leaving_between_runs(driven):
    d = driven()
    d.ready()
    d.press(" ")
    d.until(lambda: d.over)
    n = len(d.sim.writes)
    d.leave()
    d.panel.new_run()
    assert d.code() == 0 and len(d.sim.writes) == n and len(recordings(d.folder)) == 1


# --- going again ---


def test_a_new_run_begins_afresh(driven):
    d = driven()
    d.going()
    d.panel.new_run()
    assert d.all()[-1].startswith("A new run is only possible once")
    d.press("u")
    d.until(lambda: d.heard("took over 1.8"))
    d.press("u"), d.press(" ")
    d.until(lambda: d.over)
    d.said.clear()
    n = len(d.sim.commands)
    d.panel.new_run()
    d.ready()
    time.sleep(0.1)
    assert len(d.sim.commands) == n  # Start is a press of its own
    d.press("s")
    d.until(lambda: d.heard("it reports running"))
    d.press("u")
    d.until(lambda: d.heard("took over 1.8"))
    d.leave()
    assert d.code() == 0 and d.sim.commands[n:] == [START, speed(1.8), STOP]
    assert len(recordings(d.folder)) == 2


def test_a_treadmill_left_on_stopping_is_not_started_again(driven):
    d = driven("stays-stopping")
    d.going()
    d.press(" ")
    d.until(lambda: d.panel.view().run.readings.can_confirm)
    assert d.panel.view().alert
    d.press("y")
    d.until(lambda: d.over)
    v = d.panel.view()
    assert v.can_go_again and v.stop_confirmed and not v.alert and not v.run.readings.can_confirm
    d.said.clear()
    d.panel.new_run()
    d.until(lambda: d.heard("Start is not possible now: the treadmill reports: stopping"))
    d.press("s")
    d.until(lambda: d.heard("Start was not sent"))
    d.leave()  # this run started nothing, so another Stop could only do harm
    assert d.code() == 1 and d.sim.commands == [START, STOP]


def test_the_warning_to_pull_the_plug_outlasts_other_messages(driven):
    d = driven(stopping=40)
    d.going()
    d.panel.say("WARNING: pull the power plug if so")
    d.panel.say("WARNING: unrelated")
    d.panel.say("... PULL THE POWER PLUG ...")
    d.panel.say("something else")
    assert d.panel.view().alert == "... PULL THE POWER PLUG ...\nWARNING: pull the power plug if so"
    d.press(" ")
    d.until(lambda: d.over)
    assert d.panel.view().alert == ""


def test_the_warning_of_a_silent_treadmill_is_an_alert(driven):
    d = driven(timeouts={"silent_after": 0.3, "fresh_for": 5})
    d.going()
    d.sim.quiet |= {"state", "speed"}
    d.until(lambda: d.panel.view().run.readings.silent and d.heard("no longer hears"))
    d.panel.say("something else")
    assert "no longer hears" in d.panel.view().alert
    d.sim.quiet.clear()


# --- what goes wrong ---


def test_no_recording_no_run(driven, tmp_path, capsys):
    (tmp_path / "recordings").write_text("a file")
    d = driven()
    d.until(lambda: d.over)
    assert d.heard("Cannot create the recording") and d.panel.view().can_go_again and d.sim.writes == []
    assert capsys.readouterr().out == ""
    (tmp_path / "recordings").unlink()
    d.panel.new_run()
    d.ready()
    d.leave()
    assert d.code() == 1


def test_a_run_that_cannot_connect_can_be_tried_again(driven):
    d = driven(missing=[fitshow.SERVICE])
    d.until(lambda: d.over)
    assert d.heard("this device is missing") and d.panel.view().can_go_again


def test_a_broken_run_does_not_keep_the_app(driven, monkeypatch):
    def broken(*_args, **_kwargs):
        raise OSError("no more threads")

    monkeypatch.setattr(panel.session, "launch", broken)
    d = driven()
    d.until(lambda: d.over)
    assert d.heard("The run failed: OSError: no more threads")
    d.leave()
    assert d.code() == 1


@pytest.mark.parametrize("started", [True, False])
def test_an_error_of_the_window_ends_the_run(driven, started):
    d = driven()
    d.going() if started else d.ready()
    for _ in range(3):
        d.panel.window_failed("ValueError", time.monotonic())
        d.panel.report_error("ERROR it", "the traceback")
    d.until(lambda: d.over)
    assert d.sim.commands == ([START, STOP] if started else [])
    assert d.all().count("ERROR it") == 1
    errors = [e for e in d.last if e["kind"] == "window-error"]
    assert [(e["error"], e["traceback"]) for e in errors] == [("ERROR it", "the traceback")]
    assert d.heard("The run ended early: an error in the window: ValueError")
    assert d.last[-1]["outcome"] == "an error in the window: ValueError"
    d.said.clear()
    d.panel.new_run()  # the same error counts again in another run
    d.ready()
    d.panel.window_failed("ValueError", time.monotonic())
    assert d.panel.report_error("ERROR it", "the traceback")
    d.leave()
    assert d.code() == 1


def test_an_error_of_the_window_after_a_good_run_counts(driven):
    d = driven()
    d.going()
    d.press(" ")
    d.until(lambda: d.over)
    assert d.last[-1]["exit"] == 0
    d.panel.window_failed("ValueError", time.monotonic())
    d.leave()
    assert d.code() == 1


def test_an_error_after_a_reconnect_sends_no_stop_to_a_treadmill_that_is_stopping(driven):
    d = driven(stopping=NEVER)
    d.going()
    d.press(" ")
    d.until(lambda: d.heard("Stop was accepted"))
    d.drop()
    d.press("r")
    d.until(lambda: d.heard(MAY_RESTART + ", and it is sent"))
    d.panel.window_failed("ValueError", time.monotonic())
    d.until(lambda: d.over)
    assert d.sim.commands == [START, STOP] and not d.panel.view().can_go_again


def test_an_error_after_a_reconnect_stops_a_belt_that_runs_on(driven):
    d = driven()
    d.going()
    d.drop()
    d.press("r")
    d.until(lambda: d.heard("The belt is moving"))
    d.panel.window_failed("ValueError", time.monotonic())
    d.until(lambda: d.over)
    assert d.sim.commands == [START, STOP] and d.last[-1]["stop_confirmed"] is True


def test_an_error_of_the_window_without_a_connection_keeps_the_run(driven):
    d = driven("link-drops")
    d.going()
    d.until(lambda: d.panel.view().run.readings.lost)
    d.panel.window_failed("ValueError", time.monotonic())
    time.sleep(0.05)
    assert not d.over and d.sim.commands == [START]


def test_questions_go_on_while_nobody_reads_the_messages(driven):
    d = driven()
    d.going()
    n = sum(w in QUESTIONS for w in d.sim.writes)
    time.sleep(0.5)
    assert sum(w in QUESTIONS for w in d.sim.writes) - n > 8


def test_stop_still_works_after_an_error_on_a_belt_not_yet_known_to_run(driven):
    """Reconnected, but the speed is not reported, so the belt is not taken over."""
    d = driven(ignores_stop=2, timeouts={"stop_try_timeout": 8, "plug_interval": 8, "stop_grace": 0.05})
    d.going()
    d.drop()
    d.sim.quiet.add("speed")
    d.press("r")
    d.until(lambda: d.heard("Connected again"))
    d.panel.window_failed("ValueError", time.monotonic())
    d.until(lambda: d.sim.commands.count(STOP) == 1)
    for n, again in ((2, lambda: d.press(" ")), (3, d.leave)):
        time.sleep(0.1)
        began = time.monotonic()
        again()
        d.until(lambda: d.sim.commands.count(STOP) == n)
        assert time.monotonic() - began < 2
    d.sim.quiet.clear()
    assert d.code() == 1
