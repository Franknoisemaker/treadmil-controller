"""A run without a terminal, against a simulated treadmill that behaves as the real one."""

import asyncio
import contextlib
import time

import pytest

from treadmill import cli, fitshow, run, session
from treadmill.control import PULL_THE_PLUG
from treadmill.fitshow import QUESTIONS, START, STATUS_QUESTION, STOP
from treadmill.run import Run
from treadmill.simulator import SPEED, SimulatedTreadmill

FAST = dict(
    write_timeout=0.1, question_timeout=0.1, answer_timeout=1, state_timeout=1, learn_interval=0.05,
    speed_timeout=0.3, poll_interval=0.02, fresh_for=1, stop_try_timeout=1, retry_delay=0.005,
    plug_interval=5, watch_time=0.05, unwind_timeout=0.05, stop_grace=0.1, try_timeout=0.1,
)


def speed(kmh):
    return fitshow.target_speed(round(kmh / 0.1609344))


class Stage:
    """A run under way, with what it recorded and said."""

    def __init__(self, cap=10.0, timeouts={}, sim=None, keyboard=None, **faults):
        self.sim = sim or SimulatedTreadmill(**{"tick": 0.02, "latency": 0.002, **cli.LIKE_REAL, **faults})
        self.entries, self.said = [], []
        self.run = Run(self.sim, cap, record=self._record, say=self.said.append, **{**FAST, **timeouts})
        self.c = self.run.controller
        self.keyboard, self.keys = keyboard, []  # keys that the run gets

    def _record(self, kind, channel=None, data=None, **extra):
        self.entries.append({"kind": kind, "channel": channel, "data": data, **extra})

    async def until(self, condition):
        async with asyncio.timeout(5):
            while not condition():
                assert not self.running.done() or condition(), self.said
                await asyncio.sleep(0.001)

    def heard(self, text):
        return any(text in s for s in self.said)

    async def ready(self):
        await self.until(lambda: self.run._ready)

    async def going(self):
        await self.ready()
        self.run.start()
        await self.until(lambda: self.c.is_running)

    async def stop(self):
        self.run.stop(time.monotonic())
        return await self.running

    @property
    def end(self):
        assert self.entries[-1]["kind"] == "end"
        return self.entries[-1]


class Keys:
    """A stand-in keyboard; `press` works once a run has opened it."""

    def __init__(self, works=True):
        self.works = works

    @contextlib.contextmanager
    def __call__(self, on_key):
        self.press = on_key
        yield self.works


def scenario(**stage):
    """Run an async test body while a run is under way; it is stopped at the end."""

    def decorate(body):
        def test():
            async def main():
                s = Stage(**stage)
                s.running = asyncio.create_task(s.run.conduct(s.keyboard, s.keys.append if s.keyboard else None))
                try:
                    async with asyncio.timeout(15):
                        await body(s)
                        if not s.running.done():
                            await s.stop()
                finally:
                    s.sim.drop()
                    await s.running
                assert all(fitshow.decode_frame(w) for w in s.sim.writes)

            asyncio.run(main())

        test.__name__ = body.__name__
        return test

    return decorate


@scenario()
async def test_a_whole_run(s):
    await s.going()
    s.run.faster()
    await s.until(lambda: s.heard("took over 1.8 km/h"))
    s.run.faster()
    await s.until(lambda: s.heard("took over 2.0 km/h"))
    s.run.slower()
    await s.until(lambda: s.said.count("The treadmill took over 1.8 km/h: it is set to 1.8 km/h.") == 2)
    now = s.run.readings()
    assert (now.state, now.set_kmh, now.distance_m, now.waiting_kmh) == ("running", 1.77, 0, None) and now.elapsed_s
    assert await s.stop() == 0
    assert s.sim.commands == [START, speed(1.8), speed(2.0), speed(1.8), STOP]
    assert s.heard("The run is complete.") and s.heard("took over the start") and not s.heard("ended early")
    assert s.end["stop_confirmed"] and s.end["stop_confirmed_by"] == "treadmill" and s.end["exit"] == 0
    assert not any("fff1" in text or "2acd" in text for text in s.said)  # only in the recording
    assert {"fff1", "2acd"} < {e["channel"] for e in s.entries}


@scenario(cap=2.0)
async def test_speed_limits(s):
    await s.going()
    s.run.slower()
    assert s.said[-1].startswith("Not slower: the slowest speed is 1.6 km/h")
    s.run.faster(), s.run.faster()
    await s.until(lambda: s.heard("took over 2.0"))
    n = len(s.sim.commands)
    s.run.faster()
    assert s.said[-1] == "Not faster: the cap is 2 km/h. Nothing was sent."
    await asyncio.sleep(0.1)
    assert len(s.sim.commands) == n and speed(2.0) == s.sim.commands[-1]


def test_every_press_stays_within_the_limits():
    r = Run(SimulatedTreadmill(), 10.0, record=lambda *a, **k: None, say=lambda text: None)
    asked = []
    for change in [r.faster] * 60 + [r.slower] * 60:
        change()
        asked.append(r._asked)
    assert asked[:42] == [min(1000, 180 + 20 * n) for n in range(42)]
    assert max(asked) == 1000 and asked[-1] == 160 and asked[60] == 980


@scenario(countdown=10)
async def test_only_the_latest_early_speed_is_sent_and_only_once_running(s):
    await s.ready()
    s.run.faster()  # even before start
    s.run.start()
    await s.until(lambda: s.sim.counting)
    s.run.faster(), s.run.faster()
    assert s.run.readings().waiting_kmh == 2.2 and s.heard("2.2 km/h waits")
    await s.until(lambda: s.sim.running)
    assert s.sim.commands == [START]
    await s.until(lambda: s.heard("took over 2.2"))
    assert s.sim.commands == [START, speed(2.2)] and s.run.readings().waiting_kmh is None
    names = [e["state"] for e in s.entries if e["kind"] == "state"]
    assert names[-1] == "running"


@scenario(countdown=30)
async def test_stop_cancels_a_waiting_speed(s):
    await s.ready()
    s.run.start()
    s.run.faster()
    await s.until(lambda: s.sim.counting)
    assert await s.stop() == 0
    assert s.sim.commands == [START, STOP]
    assert s.heard("1.8 km/h was still waiting. It is cancelled and was never sent.")


@scenario(ignores_speed=True)
async def test_a_speed_that_is_not_taken_is_sent_three_times(s):
    await s.going()
    s.run.faster(), s.run.faster()
    await s.until(lambda: s.heard("WARNING: 2.0 km/h did not work after 3 tries"))
    assert s.sim.commands == [START] + [speed(2.0)] * 3
    for n in (1, 2, 3):
        assert s.heard(f"Try {n} of 3: the treadmill did not take over 2.0 km/h")
    await asyncio.sleep(0.15)
    assert len(s.sim.commands) == 4 and not s.running.done()  # the run goes on
    s.run.faster()  # counts from what the belt is set to
    await s.until(lambda: len(s.sim.commands) == 5)
    assert s.sim.commands[-1] == speed(1.8)
    assert await s.stop() == 0 and s.sim.commands[-1] == STOP


@pytest.mark.parametrize("fault", ["write_errors", "hangs"])
def test_a_speed_whose_write_fails_is_retried(fault):
    @scenario(**{fault: {SPEED: 2}})
    async def body(s):
        await s.going()
        s.run.faster()
        await s.until(lambda: s.heard("took over 1.8"))
        assert s.sim.commands == [START] + [speed(1.8)] * 3
        assert s.heard("Try 2 of 3") and s.heard("could not be written")
        assert await s.stop() == 0

    body()


@pytest.mark.parametrize("fault", ["ignores_speed", "hangs", "write_errors"])
@pytest.mark.parametrize("tries", [1, 2])
def test_a_newer_speed_replaces_the_retry(fault, tries):
    @scenario(**{fault: True if fault == "ignores_speed" else {SPEED: tries}}, timeouts={"try_timeout": 0.2})
    async def body(s):
        await s.going()
        s.run.faster()
        await s.until(lambda: len(s.sim.commands) == 1 + tries)
        s.run.faster()
        at = len(s.sim.commands)
        await s.until(lambda: len(s.sim.commands) > at)
        await asyncio.sleep(0.3)
        assert speed(1.8) not in s.sim.commands[at:] and s.sim.commands[at] == speed(2.0)

    body()


def test_a_newer_speed_right_after_the_last_try_is_not_given_up():
    @scenario()
    async def body(s):
        await s.going()
        tries = []

        async def try_speed(kmh, **_):
            tries.append(kmh)
            if len(tries) == 3:
                s.run.faster()  # the watch has ended, but `_send` has not resumed
            return "not set" if kmh == 1.8 else None

        s.c.try_speed = try_speed
        s.run.faster()
        await s.until(lambda: len(tries) == 4)
        assert tries == [1.8, 1.8, 1.8, 2.0] and s.run._asked == 200
        assert not s.heard("given up")

    body()


@scenario(state=0x03, speed=100)
async def test_no_speed_for_a_belt_that_this_app_did_not_start(s):
    await s.ready()
    s.run.faster()
    assert "this app did not start the belt" in s.said[-1] and "Stop (Space) works" in s.said[-1]
    await asyncio.sleep(0.1)
    assert not s.running.done() and s.sim.commands == []
    assert await s.stop() == 0 and s.sim.commands == [STOP]


@scenario()
async def test_a_held_speed_is_not_sent_when_somebody_else_starts_the_belt(s):
    await s.ready()
    s.run.faster()
    s.sim.running = True
    await s.until(lambda: s.c.is_running)
    await asyncio.sleep(0.1)
    assert not s.running.done() and s.sim.commands == []
    assert await s.stop() == 0 and s.sim.commands == [STOP]


@pytest.mark.parametrize("fault", [{"ignores_speed": True}, {"hangs": {SPEED: 9}}, {"write_errors": {SPEED: 9}}])
def test_stop_replaces_the_retry(fault):
    @scenario(**fault, timeouts={"try_timeout": 0.2})
    async def body(s):
        await s.going()
        s.run.faster()
        await s.until(lambda: len(s.sim.commands) == 2)
        at = len(s.sim.writes)
        assert await s.stop() == 0
        assert next(w for w in s.sim.writes[at:] if w not in QUESTIONS) == STOP
        assert s.sim.commands == [START, speed(1.8), STOP]
        stop = next(e for e in s.entries if e["data"] == STOP)
        assert 0 <= stop["since_stop_ms"] < 500

    body()


@scenario(timeouts={"too_fast_time": 0.05})
async def test_an_ignored_lower_speed_is_not_too_fast(s):
    await s.going()
    for _ in range(4):
        s.run.faster()
    await s.until(lambda: s.c._asked_speed == 240 and s.run._request is None)
    s.sim.ignores_speed = True
    for _ in range(4):
        s.run.slower()
    await s.until(lambda: s.heard("WARNING: 1.6 km/h did not work"))
    await asyncio.sleep(0.15)
    assert not s.c.has_ended and STOP not in s.sim.commands
    s.sim.target = 200  # 3.2 km/h: above both
    await s.running
    assert s.heard("the speed is too high") and s.sim.commands[-1] == STOP and s.end["exit"] == 1


@pytest.mark.parametrize("state, says", [(0x02, "start countdown"), (0x03, "running"), (0x04, "stopping"),
                                         (None, "did not report its state")])
def test_start_only_at_rest(state, says):
    faults = {"state": state} if state is not None else {"silent": {STATUS_QUESTION}}

    @scenario(**faults)
    async def body(s):
        s.run.start()
        assert s.heard("Not ready yet")
        await s.ready()
        assert any(says in t for t in s.said)
        s.said.clear()  # "Not ready yet" ends the same way
        s.run.start()
        await s.until(lambda: s.heard("Start was not sent."))
        assert s.sim.commands == [] and any(says in t for t in s.said) and not s.running.done()
        s.sim.silent.clear()
        s.sim.state = fitshow.IDLE  # it may be possible later
        await s.until(lambda: s.c.state and s.c.state.code == fitshow.IDLE)
        s.run.start()
        await s.until(lambda: s.sim.commands == [START])

    body()


@scenario(silent={START}, timeouts={"answer_timeout": 0.02})
async def test_start_is_sent_once_even_unanswered(s):
    await s.ready()
    s.run.start(), s.run.start()
    await s.until(lambda: s.c.is_running)
    s.run.start()
    await asyncio.sleep(0.05)
    assert s.sim.commands == [START] and s.said.count("You already asked for a start in this run, so it is not sent again.") == 2


@pytest.mark.parametrize("state", [0x00, 0x03])
def test_stop_before_start_is_written(state):
    @scenario(state=state)
    async def body(s):
        await s.until(lambda: s.c.stop_without_start)  # may still be asking
        assert await s.stop() == 0
        assert s.sim.commands == [STOP] and s.end["stop_confirmed"]

    body()


@pytest.mark.parametrize("leave", ["stop", "plug"])
def test_a_treadmill_still_stopping_from_an_earlier_run(leave):
    sim = SimulatedTreadmill(**{**cli.LIKE_REAL, "tick": 0.02, "latency": 0.002, "state": fitshow.STOPPING})
    sim._ends_in = float("inf")

    @scenario(sim=sim)
    async def body(s):
        await s.until(lambda: s.heard("Stop sent again now could start the belt again"))
        assert s.heard("Start is not possible now") and s.heard("pull the power plug")
        if leave == "plug":
            sim.drop()
            assert await s.running == 1 and sim.commands == []
        else:  # still written in any state; that it starts the belt is noticed
            assert await s.stop() == 1 and sim.commands == [STOP, STOP]
            assert s.heard(PULL_THE_PLUG)

    body()


@pytest.mark.parametrize("state", [fitshow.IDLE, fitshow.RUNNING])
def test_no_warning_about_stop_in_other_states(state):
    @scenario(state=state)
    async def body(s):
        await s.ready()
        assert not s.heard("could start the belt again")

    body()


def test_stop_before_the_channels_are_subscribed_sends_nothing():
    class Slow(SimulatedTreadmill):
        async def connect(self, on_drop):
            await asyncio.sleep(30)

    @scenario(sim=Slow())
    async def body(s):
        await asyncio.sleep(0.01)
        assert await s.stop() == 1
        assert s.sim.writes == [] and s.heard("never started the belt")

    body()


@scenario(stopping=float("inf"), timeouts={"plug_interval": 0.1})
async def test_the_owner_confirms_a_standstill(s):
    s.c.has_standstill_key = True
    await s.going()
    s.run.confirm_standstill(time.monotonic())
    s.run.stop(time.monotonic())
    await s.until(lambda: s.run.readings().can_confirm)
    n = len(s.sim.writes)
    s.run.confirm_standstill(time.monotonic())
    assert await s.running == 1
    assert len(s.sim.writes) == n and s.sim.commands == [START, STOP] and PULL_THE_PLUG not in s.said
    assert s.end["stop_confirmed"] is False and s.end["stop_confirmed_by"] == "owner"
    assert "You confirmed" in s.end["stop"]


@scenario()
async def test_nothing_but_stop_after_the_end(s):
    await s.going()
    s.run.stop(time.monotonic())
    for action in (s.run.start, s.run.faster, s.run.slower):
        action()
        assert "This run has ended" in s.said[-1]
    await s.running
    assert s.sim.commands == [START, STOP]


@scenario()
async def test_a_drop_ends_the_run(s):
    await s.going()
    s.sim.drop()
    assert await s.running == 1
    assert "disconnect" in [e["kind"] for e in s.entries] and s.heard(PULL_THE_PLUG)
    assert s.sim.commands[-1] == STOP and s.end["outcome"] == "the Bluetooth connection dropped"


@scenario()
async def test_an_error_in_the_run_sends_stop(s):
    await s.going()
    s.c.try_speed = None  # a bug
    s.run.faster()
    assert await s.running == 1
    assert s.sim.commands == [START, STOP] and "TypeError" in s.end["outcome"] and s.end["stop_confirmed"]


@scenario()
async def test_a_cancelled_run_sends_stop(s):
    await s.going()
    s.running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await s.running
    assert s.sim.commands == [START, STOP] and s.end["stop_confirmed"]
    s.running = asyncio.create_task(asyncio.sleep(0))


@scenario(write_errors={START: 1})
async def test_a_start_that_cannot_be_written_ends_the_run(s):
    await s.ready()
    s.run.start()
    assert await s.running == 1
    assert s.sim.commands == [START, STOP] and "'start' could not be written" in s.end["outcome"]


def test_the_mac_is_kept_awake_from_connecting_until_stop_is_confirmed(monkeypatch):
    log = []

    class Logs(SimulatedTreadmill):
        async def connect(self, on_drop):
            log.append("connect")
            await super().connect(on_drop)

    @scenario(sim=Logs(tick=0.02, latency=0.002, **cli.LIKE_REAL))
    async def body(s):
        @contextlib.contextmanager
        def keep_awake(_say):
            log.append("awake")
            yield
            log.append(("may sleep", s.c.stop_result.confirmed))

        monkeypatch.setattr(session, "keep_awake", keep_awake)
        await s.going()
        assert log == ["awake", "connect"]
        await s.stop()
        assert log == ["awake", "connect", ("may sleep", True)]

    body()


@pytest.mark.parametrize("key, ago", [(None, 0), (" ", 0.3)])
def test_the_end_of_input_and_space_stop_the_belt(key, ago):
    keys = Keys()

    @scenario(keyboard=keys)
    async def body(s):
        await s.going()
        keys.press(key, time.monotonic() - ago)
        assert await s.running == 0
        assert s.sim.commands == [START, STOP] and s.end["stop_confirmed"] is True
        stop = next(e for e in s.entries if e["data"] == STOP)
        assert ago * 1000 <= stop["since_stop_ms"] < ago * 1000 + 500  # timed at the key, not at its handling

    body()


@scenario(keyboard=Keys(works=False))
async def test_no_run_without_a_working_keyboard(s):
    assert await s.running == 1
    assert s.sim._ticker is None and s.sim.writes == []  # never connected
    assert "cannot read single keys" in s.end["outcome"]


def test_a_slow_start_is_told_and_the_run_goes_on(monkeypatch):
    monkeypatch.setattr(run, "SLOW_START", 0.1)

    @scenario(countdown=25)
    async def body(s):
        await s.ready()
        s.run.start()
        s.run.faster()
        await s.until(lambda: s.heard("WARNING: the treadmill has not reported running within 0.1 s"))
        assert s.sim.commands == [START] and not s.heard("took over the start")
        await s.until(lambda: s.heard("took over the start"))
        await s.until(lambda: s.heard("took over 1.8"))
        assert s.sim.commands == [START, speed(1.8)]
        assert await s.stop() == 0

    body()


def test_the_limits_are_the_approved_ones():
    c = Run(SimulatedTreadmill(), 10.0, record=lambda *a, **k: None, say=lambda text: None).controller
    assert (c._try_timeout, run.TRIES, run.STEP_UNITS) == (2.0, 3, 20)
