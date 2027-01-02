"""The write point and Stop, against a simulated treadmill."""

import asyncio
import time
from decimal import Decimal
from pathlib import Path

import pytest

from treadmill import cli, fitshow, ftms
from treadmill.control import (
    NOT_CONFIRMED, OFFER_STANDSTILL, PULL_THE_PLUG, CannotStart, CommandFailed, Controller, RunEnded, Superseded,
    _Message,
)
from treadmill.fitshow import MPH, RANGE_QUESTION, START, STATUS_QUESTION, STOP
from treadmill.recording import Recorder, load_recording
from treadmill.simulator import SPEED, SimulatedTreadmill, key_of

# Long where running out would change a result, short where a test waits it out.
FAST = dict(
    write_timeout=0.1, question_timeout=0.1, answer_timeout=1, state_timeout=1, learn_interval=0.03,
    speed_timeout=0.3, poll_interval=0.02, fresh_for=1, stop_try_timeout=1, retry_delay=0.005,
    plug_interval=5, watch_time=0.05, unwind_timeout=0.05, stop_grace=0.1,
)
SEEMS = "Stop seems to have worked"
ACCEPTED = "Stop was accepted"
NOT_AGAIN = "Stop is not sent again"
CAPTURE = Path(__file__).parent.parent / "docs/hardware/captures/belt-test-2026-12-30-171222-real.jsonl"


def frame(payload):
    return fitshow.encode_frame(bytes.fromhex(payload))


def status(state):
    return fitshow.encode_frame(bytes([0x51, state]))


def data(units):
    """A speed report; the units are the treadmill's own, 0.01 mph."""
    return b"\x84\x05" + units.to_bytes(2, "little") + bytes(11)


class Rig:
    """A controller on a simulated treadmill, with what it recorded and said.

    With `unplug`, the owner follows the n-th advice to pull the plug.
    """

    def __init__(self, cap=10.0, timeouts={}, learn=True, unplug=0, sim=None, base=FAST, **faults):
        self.sim = sim or SimulatedTreadmill(**{"tick": 0.01, "latency": 0.002, **faults})
        self.entries, self.said = [], []
        self.learn, self.unplug = learn, unplug
        self.c = Controller(self.sim, cap, record=self._record, say=self._say, **{**base, **timeouts})

    def _record(self, kind, channel=None, data=None, **extra):
        self.entries.append({"kind": kind, "channel": channel, "data": data, **extra})

    def _say(self, text):
        self.said.append(text)
        if text == PULL_THE_PLUG and self.said.count(text) == self.unplug:
            asyncio.get_running_loop().call_soon(self.sim.drop)

    def stops(self):
        return [e for e in self.entries if e["kind"] == "command" and e["data"] == STOP]

    async def __aenter__(self):
        await self.sim.connect(self.c.on_drop)
        for channel in ("fff1", "2acd", "2ad3", "2ada"):
            await self.sim.subscribe(channel, lambda d, ch=channel: self.c.on_data(ch, d))
        if self.learn:
            await self.c.learn()
        return self

    async def __aexit__(self, *exc):
        if exc[0]:
            self.sim.drop()  # so that Stop does not go on for ever
        # Stop goes on while connected, so a test that never ends it must be cut off.
        cut_off = asyncio.create_task(self.cut_off())
        await self.c.finish()
        assert not cut_off.done(), "Stop was never confirmed"
        cut_off.cancel()
        await self.sim.close()
        for w in self.sim.writes:  # whatever happened: intact FitShow frames only
            assert w in (START, STOP, STATUS_QUESTION, RANGE_QUESTION) or key_of(w) == SPEED
            assert fitshow.decode_frame(w)

    async def cut_off(self):
        for _ in range(80):
            await asyncio.sleep(0.1)
            if self.sim.tick == 60:  # does not end by itself
                self.sim._end()
        self.sim.drop()

    async def until(self, condition):
        async with asyncio.timeout(3):
            while not condition():
                await asyncio.sleep(0)

    async def finish(self):
        self.c.request_stop()
        await self.c.finish()
        return self.c.stop_result

    async def moving(self):
        await self.c.start()
        await self.until(lambda: self.c._speed)


def scenario(**rig):
    """Run an async test body with a Rig."""

    def decorate(body):
        def test():
            async def main():
                async with Rig(**rig) as r:
                    await body(r)

            asyncio.run(main())

        test.__name__ = body.__name__
        return test

    return decorate


QUIET = dict(tick=60, learn=False)  # the test sends the speeds itself


async def started(r, ask):
    r.sim.send("2acd", data(0))
    await r.c.learn()
    await r.c.start()
    if ask:
        await r.c.set_speed(ask)


def test_every_frame_is_byte_exact_on_fff2_in_the_recording(tmp_path):
    recorder = Recorder(tmp_path, simulated=True)

    async def main():
        async with Rig(learn=False) as r:
            r.c._record_to = recorder.write
            await r.c.learn()
            await r.c.start()
            await r.c.set_speed(1.6)
            await r.c.set_speed(10.0)
            assert (await r.finish()).confirmed
            return r.sim.writes

    writes = asyncio.run(main())
    assert recorder.close() is None
    entries = load_recording(recorder.path)
    sent = [e for e in entries if e["kind"] in ("command", "question")]
    assert [w.hex(" ") for w in writes] == [e["bytes"] for e in sent]
    assert {e["channel"] for e in sent} == {"fff2"}
    start = "02 53 01 00 00 00 00 00 00 00 00 52 03"
    assert [e["bytes"] for e in sent if e["kind"] == "command"] == [
        start, "02 53 02 0a 00 5b 03", "02 53 02 3e 00 6f 03", "02 53 03 50 03",
    ]
    assert {e["bytes"] for e in sent if e["kind"] == "question"} == {"02 51 51 03", "02 50 02 52 03"}
    assert [(e["unit"], e["bytes"]) for e in entries if e["kind"] == "unit"] == [("mph", "02 50 02 64 0a 00 3c 03")]


# --- unit and cap ---


KMH_PER_STEP = Decimal("1.609344") / 10  # on purpose not the app's own conversion


def checked(cap, steps, asked_units=None):
    """What the write point makes of a set-speed frame: the byte, and what it said."""
    said = []
    c = Controller(SimulatedTreadmill(), cap, say=said.append)
    c.start_attempted, c.unit = True, MPH
    message = _Message(fitshow.target_speed(steps), asked_units=asked_units)
    c._check_command(message)
    return fitshow.target_steps(message.data), said


def test_no_speed_byte_is_above_the_cap_and_each_is_near_the_request():
    for cap in range(17, 101):
        for request in range(16, 121):
            nearest = min(range(256), key=lambda n: abs(n * KMH_PER_STEP - Decimal(request) / 10))
            assert MPH.nearest_steps(Decimal(request) / 10) == nearest
            steps, said = checked(cap / 10, nearest, request * 10)
            assert 10 <= steps <= 62 and steps * KMH_PER_STEP <= Decimal(cap) / 10
            assert len(said) == (steps < nearest) and all(f"lowered from {request / 10:g} to" in s for s in said)
            if request < cap:
                assert abs(steps * KMH_PER_STEP - Decimal(request) / 10) <= Decimal("0.1")
            if request > cap:
                assert said


def test_no_raw_frame_passes_the_cap():
    for cap in range(17, 101):
        for raw in range(10, 256):
            steps, said = checked(cap / 10, raw)
            assert steps * KMH_PER_STEP <= Decimal(cap) / 10 and steps <= 62
            assert (steps, len(said)) == (raw, 0) or (steps < raw and "Speed lowered from" in said[0])
            assert (steps + 1) * KMH_PER_STEP > Decimal(cap) / 10 or steps == raw  # no lower than needed


@scenario(reports_set_speed=True, tick=0.005)
async def test_the_belt_runs_at_every_speed_asked_for(r):
    await r.c.start()
    for tenths in range(16, 101):
        n = len(r.sim.commands)
        await r.c.set_speed(tenths / 10)
        (sent,) = r.sim.commands[n:]
        await r.until(lambda: r.sim.speed == r.sim.target == sent[3] * 10)
        await r.until(lambda: r.c._speed == round(r.sim.speed * 1.609344))
        assert abs(r.sim.speed / 100 * 1.609344 - tenths / 10) <= 0.1
        assert abs(r.c.monitor.speed_kmh - tenths / 10) <= 0.1
        assert r.c._too_fast_timer is None
        if tenths in (16, 100):
            assert sent == frame("53 02 0a 00" if tenths == 16 else "53 02 3e 00")
    assert not any("lowered" in s for s in r.said)
    r.c.check_running()


@pytest.mark.parametrize(
    "cap, ask, written, lowered",
    [(10, 12, "3e", True), (10, 10, "3e", False), (5, 1e9, "1f", True), (5, 5, "1f", False), (10, 2, "0c", False),
     (2.5, 2.5, "0f", True), (1.7, 1.7, "0a", True), (1.7, 1.6, "0a", False)],
)
def test_speed_is_converted_and_capped(cap, ask, written, lowered):
    async def main():
        async with Rig(cap=cap) as r:
            await r.c.start()
            await r.c.set_speed(ask)
            assert r.sim.commands[-1] == frame(f"53 02 {written} 00")
            assert any("lowered" in s for s in r.said) == lowered

    asyncio.run(main())


@pytest.mark.parametrize(
    "cap, ask, says",
    [(10, 12, "Speed lowered from 12 to 9.98 km/h: the cap is 10 km/h."),
     (5.4, 5.4, "Speed lowered from 5.4 to 5.31 km/h: the cap is 5.4 km/h.")],
)
def test_lowering_is_told_in_real_kmh(cap, ask, says):
    async def main():
        async with Rig(cap=cap) as r:
            await r.c.start()
            await r.c.set_speed(ask)
            assert says in r.said

    asyncio.run(main())


@scenario(cap=5)
async def test_raw_frame_over_the_cap_is_lowered(r):
    await r.c.start()
    await r.c.send(frame("53 02 ff 00"))
    assert r.sim.commands[-1] == frame("53 02 1f 00")
    assert "Speed lowered from 41.04 to 4.99 km/h: the cap is 5 km/h." in r.said


@scenario()
async def test_commands_name_the_treadmills_own_unit(r):
    await r.c.start()
    await r.c.set_speed(1.6)
    assert "-> set speed 1.61 km/h, 1 mph  (02 53 02 0a 00 5b 03)" in r.said


@scenario()
async def test_a_raw_speed_below_the_slowest_is_refused(r):
    await r.c.start()
    with pytest.raises(ftms.LimitError, match=r"the slowest speed is 1\.6 km/h \(1 mile per hour\)"):
        await r.c.send(frame("53 02 09 00"))
    assert r.sim.commands == [START]


@scenario()
async def test_write_point_refuses_other_bytes(r):
    await r.c.start()
    before = list(r.sim.commands)
    refused = ["", "07", "08 01", "00", "02 64 00", "02 53 02 0a 00 5a 03", "02 53 02 0a 5b 03"]
    refused += [frame(p).hex() for p in ("5306", "530a", "53020a01", "53020a", "530a00", "5304", "53020900", "53020000",
                                         "5301", "5100")]
    for raw in refused:
        with pytest.raises(ValueError):
            await r.c.send(bytes.fromhex(raw))
    assert r.sim.commands == before
    await r.c.set_speed(2.0)  # and the run goes on


@scenario()
async def test_no_command_goes_before_start(r):
    with pytest.raises(ValueError):
        await r.c.set_speed(1.6)
    with pytest.raises(ValueError):
        await r.c.try_speed(1.6, wanted=lambda: True)
    assert r.sim.commands == []


@pytest.mark.parametrize("cap", [10.1, 1.6, float("nan"), "5", True])
def test_controller_refuses_a_bad_cap(cap):
    with pytest.raises(ftms.LimitError):
        Controller(SimulatedTreadmill(), cap)


def test_silence_and_letting_go_have_the_approved_times():
    c = Controller(SimulatedTreadmill())
    assert (c._silent_after, c._let_go_after) == (5.0, 60.0)


def test_the_approved_limits_are_the_defaults():
    c = Controller(SimulatedTreadmill())
    assert (c._plug_interval, c._watch_time, c._too_fast_time, c._late_rest_time) == (5, 10, 3, 2)
    assert (c._stop_try_timeout, c._poll_interval, c._fresh_for) == (1, 1, 3)
    assert (c._stop_grace, c._retry_delay) == (0.4, 0.4)


@scenario()
async def test_an_unreadable_range_does_not_replace_a_readable_one(r):
    r.sim.send("fff1", RANGE_QUESTION)  # an echo of the question
    assert r.c.unit is MPH
    await r.c.start()


@scenario()
async def test_the_unit_does_not_change_after_start(r):
    await r.c.start()
    r.sim.send("fff1", frame("50 02 3e 06 01"))
    r.sim.send("fff1", RANGE_QUESTION)
    assert r.c.unit is MPH
    await r.c.set_speed(2.0)
    assert r.sim.commands[-1] == frame("53 02 0c 00")


# --- before start ---


@pytest.mark.parametrize(
    "faults, says",
    [
        ({"range_answer": bytes.fromhex("5002500500")}, "02 50 02 50 05 00 .* is not the known one"),
        ({"range_answer": bytes.fromhex("50023e0601")}, "02 50 02 3e 06 01 .* is not the known one"),
        ({"range_answer": bytes.fromhex("5002640a01")}, "is not the known one"),
        ({"range_answer": bytes.fromhex("50025f0800")}, "is not the known one"),
        ({"range_answer": bytes.fromhex("5002640a")}, "cannot be read .02 50 02 64 0a"),
        ({"range_answer": bytes.fromhex("5002640a0000")}, "cannot be read"),
        ({"range_answer": None}, "did not say its speed range"),
        ({"state": 0x05}, "reports: error"),
        ({"state": 0x06}, "reports: stopped by the safety key"),
        ({"state": 0x02}, "reports: start countdown"),
        ({"state": 0x04}, "reports: stopping"),
        ({"state": 0x03}, "reports: running"),
        ({"state": 0x0A}, "reports: paused"),
        ({"state": 0x63}, "reports: unknown state 63"),
        ({"silent": {STATUS_QUESTION}}, "did not report its state"),
        ({"write_errors": {STATUS_QUESTION: 99}}, "did not report its state"),
        ({"speed": 300, "slows_by": 0}, "may already be moving: the treadmill is set to 4.8 km/h"),
        ({"tick": 60}, "does not report the speed it is set to"),
    ],
)
def test_no_start_without_a_unit_a_resting_state_and_speed_0(faults, says):
    async def main():
        async with Rig(learn=False, **faults) as r:
            with pytest.raises(CannotStart, match=says):
                await r.c.learn()
            with pytest.raises(CannotStart, match=says):  # the write point checks it too
                await r.c.start()
            await r.c.finish()
            assert r.sim.commands == [] and r.c.stop_result is None

    asyncio.run(main())


@pytest.mark.parametrize("state", [0x00, 0x01])
def test_resting_states_allow_a_start(state):
    async def main():
        async with Rig(state=state) as r:
            await r.c.start()
            assert r.sim.commands == [START]

    asyncio.run(main())


@pytest.mark.parametrize(
    "faults, asked", [({"silent": {STATUS_QUESTION}}, STATUS_QUESTION), ({"range_answer": None}, RANGE_QUESTION)]
)
def test_questions_before_start_are_asked_three_times(faults, asked):
    async def main():
        async with Rig(learn=False, timeouts={"poll_interval": 60}, **faults) as r:
            with pytest.raises(CannotStart):
                await r.c.learn()
            assert r.sim.writes.count(asked) == 3

    asyncio.run(main())


@pytest.mark.parametrize("what, says", [("_state_at", "no longer reports its state"), ("_speed_at", "no longer reports the speed it is set to")])
def test_an_old_report_does_not_allow_a_start(what, says):
    async def main():
        async with Rig(tick=60, learn=False, timeouts={"poll_interval": 60}) as r:
            r.sim.send("2acd", data(0))
            await r.c.learn()
            setattr(r.c, what, time.monotonic() - 1.5)
            with pytest.raises(CannotStart, match=says):
                await r.c.start()
            assert r.sim.commands == []

    asyncio.run(main())


@scenario()
async def test_a_state_reported_after_the_check_still_prevents_the_start(r):
    r.sim.send("fff1", status(0x06))
    with pytest.raises(CannotStart, match="safety key"):
        await r.c.start()
    assert r.sim.commands == []


# --- answers, and the state after each command ---


@pytest.mark.parametrize(
    "answers, shown", [("echo", START.hex(" ")), ("odd", "aa 55"), ("status", "02 51 03 52 03"), (None, None)]
)
def test_answers_are_shown_raw_and_never_end_the_test(answers, shown):
    async def main():
        async with Rig(answers=answers, timeouts={"answer_timeout": 0.05}) as r:
            await r.c.start()
            assert ("<- start: no answer" in r.said) == (shown is None)
            if shown:
                assert any(s.startswith(f"<- fff1  {shown}") for s in r.said)
            assert "State after 'start': running" in r.said
            await r.c.set_speed(2.0)
            await r.until(lambda: r.c._speed == 193)  # 1.2 mph

    asyncio.run(main())


@scenario(
    answers=None, countdown=9999, timeouts={"answer_timeout": 0.05, "state_timeout": 0.05, "poll_interval": 5}
)
async def test_a_late_answer_to_a_poll_is_not_the_answer_to_a_command(r):
    r.sim.silent.add(STATUS_QUESTION)
    asked = r.sim.writes.count(STATUS_QUESTION)
    r.c._ask_now()
    await r.until(lambda: r.sim.writes.count(STATUS_QUESTION) > asked)
    task = asyncio.create_task(r.c.start())
    await r.until(lambda: START in r.sim.writes)
    r.sim.send("fff1", status(0x00))
    await task
    assert "<- start: no answer" in r.said
    r.sim.silent.clear()


@scenario(countdown=3, tick=0.2)
async def test_the_countdown_is_named_with_its_seconds(r):
    await r.c.start()
    assert "State after 'start': start countdown, 3 s left" in r.said


@scenario(timeouts={"state_timeout": 0.05})
async def test_a_missing_state_after_a_command_is_said_and_no_failure(r):
    r.sim.quiet.add("state")
    await r.c.start()
    assert "State after 'start': not reported" in r.said
    r.c.check_running()
    r.sim.quiet.clear()


@scenario()
async def test_the_named_state_follows_whichever_channel_reports_a_change(r):
    r.sim.tick = 60
    r.sim.quiet.add("state")

    def name(channel, raw):
        r.c.on_data(channel, raw)
        return r.c.named_state

    assert r.c.named_state == "idle"
    assert name("2ad3", b"\x00\x0e") == "start countdown"
    assert name("fff1", status(0x00)) == "start countdown"  # polled again, so nothing new
    assert name("fff1", frame("51 02 03")) == "start countdown, 3 s left"
    assert name("2ad3", b"\x00\x0e") == "start countdown, 3 s left"
    assert name("fff1", status(0x03)) == name("2ada", b"\x04") == "running"
    assert name("2ada", b"\x02\x01") == "stopping"
    assert name("2ad3", b"\x00\x01") == "idle"
    assert name("fff1", status(0x03)) == "idle"
    assert name("fff1", status(0x01)) == "ended"
    assert name("2ad3", b"\x00\x0f") == "ended"  # the answer to a repeated Stop
    assert name("2ad3", b"\x00\x0e") == "start countdown"  # but a new start is news
    assert r.c.state.code == 0x01  # Stop goes on using this one
    r.c.on_data("fff1", status(0x00))
    r.c.on_data("2acd", data(0))
    assert r.said[-1] == "   2acd  set to 0.0 km/h, 0 m, 0 s  [idle]"


@scenario()
async def test_odd_frames_are_shown_raw_and_harmless(r):
    r.sim.send("fff1", b"\x80")
    r.sim.send("fff1", b"")
    r.sim.send("fff1", b"\x02\x51\x05\x00\x03")
    r.sim.send("2acd", b"\x84\x05\x01")
    r.sim.send("2ada", b"\x77")
    r.sim.send("2ada", b"\xff")  # control over FTMS, which the app does not have
    await r.c.start()
    r.sim.send("2ada", b"\xff")
    for raw in ("<- fff1  80", "(empty)", "02 51 05 00 03", "not understood: 84 05 01", "not understood: 77"):
        assert any(raw in s for s in r.said), raw
    r.c.check_running()


# --- writes that fail ---

STEPS = [(START, "start"), (SPEED, "set speed 1.61 km/h, 1 mph")]


@pytest.mark.parametrize("fault", ["write_errors", "hangs"])
@pytest.mark.parametrize("key, name", STEPS)
def test_a_failing_write_is_not_repeated_and_stop_follows(key, name, fault):
    async def main():
        async with Rig(**{fault: {key: 9}}) as r:
            with pytest.raises(CommandFailed, match=f"'{name}' could not be written"):
                await r.c.start()
                await r.c.set_speed(1.6)
            with pytest.raises(RunEnded):
                await r.c.set_speed(2.0)
            await r.c.finish()
            at = [key_of(w) for w in r.sim.commands].index(key)
            assert r.sim.commands[at + 1:] and set(r.sim.commands[at + 1:]) == {STOP}
            assert r.c.stop_result.confirmed

    asyncio.run(main())


@pytest.mark.parametrize("fault", ["write_errors", "hangs"])
def test_a_failing_question_is_recorded_and_the_run_goes_on(fault):
    async def main():
        async with Rig(**{fault: {STATUS_QUESTION: 2, RANGE_QUESTION: 1}}, timeouts={"question_timeout": 0.02}) as r:
            await r.c.start()
            failed = [e["data"] for e in r.entries if e["kind"] == "write-failed"]
            assert sorted(failed) == sorted([STATUS_QUESTION] * 2 + [RANGE_QUESTION])
            r.c.check_running()

    asyncio.run(main())


@scenario()
async def test_the_state_is_asked_for_all_the_time(r):
    await r.c.start()
    for _ in range(3):
        n = r.sim.writes.count(STATUS_QUESTION)
        await r.until(lambda: r.sim.writes.count(STATUS_QUESTION) > n)


# --- Stop goes first ---


async def reach(r, step):
    """Leave the run with `step` in flight; returns the unfinished command."""
    todo = [r.c.start, lambda: r.c.set_speed(1.6), lambda: r.c.set_speed(2.0)]
    for command in todo[:step]:
        await command()
    before = len(r.sim.commands)
    task = asyncio.create_task(todo[step]())
    await r.until(lambda: len(r.sim.commands) > before)
    return task


class SlowQuestions(SimulatedTreadmill):
    """Every question's write hangs, once `slow` is set."""

    slow = False

    async def write(self, frame):
        if self.slow and frame in fitshow.QUESTIONS:
            self.writes.append(frame)
            await asyncio.Event().wait()
        await super().write(frame)


@pytest.mark.parametrize("fault", ["silent", "hangs"])
@pytest.mark.parametrize("step", range(3))
def test_stop_overtakes_a_command_in_flight_and_the_queue(step, fault):
    async def main():
        async with Rig(timeouts={"write_timeout": 5, "answer_timeout": 5}) as r:
            todo = asyncio.create_task(reach(r, step - 1)) if step else None
            if todo:
                await (await todo)
            key = [START, SPEED, SPEED][step]
            if fault == "silent":
                r.sim.silent.add(key)
            else:
                r.sim.hangs[key] = 1
            before = len(r.sim.commands)
            in_flight = asyncio.create_task([r.c.start, lambda: r.c.set_speed(1.6), lambda: r.c.set_speed(2.4)][step]())
            await r.until(lambda: len(r.sim.commands) > before)
            queued = [asyncio.create_task(r.c.set_speed(s)) for s in (2.0, 3.0)]
            await asyncio.sleep(0.01)
            at = len(r.sim.writes)
            r.c.owner_stop(time.monotonic())
            results = await asyncio.gather(in_flight, *queued, return_exceptions=True)
            assert all(isinstance(e, RunEnded) for e in results)
            await r.c.finish()
            assert r.sim.writes[at] == STOP  # not even a question before it
            assert set(r.sim.writes[at:]) == {STOP, STATUS_QUESTION}
            assert 0 <= r.stops()[0]["since_stop_ms"] < 500
            assert r.c.stopped_by_owner and r.c.stop_result.confirmed

    asyncio.run(main())


def test_stop_overtakes_a_question_in_flight():
    async def main():
        sim = SlowQuestions(tick=0.01, latency=0.002)
        async with Rig(sim=sim, timeouts={"question_timeout": 60}) as r:
            await r.moving()
            sim.slow = True
            n = len(sim.writes)
            await r.until(lambda: len(sim.writes) > n)
            r.c.owner_stop(time.monotonic())
            await r.until(lambda: r.stops())
            assert sim.writes[n + 1] == STOP and r.stops()[0]["since_stop_ms"] < 500
            sim.slow = False
            await r.c.finish()
            assert r.c.stop_result.confirmed

    asyncio.run(main())


@scenario()
async def test_stop_wins_when_asked_in_the_same_instant_as_a_start(r):
    task = asyncio.create_task(r.c.start())
    await asyncio.sleep(0)
    assert START not in r.sim.writes
    r.c.owner_stop(time.monotonic())
    with pytest.raises(RunEnded):
        await task
    await r.c.finish()
    assert r.sim.commands == [] and r.c.stop_result is None  # nothing to stop


@scenario(hangs={START: 1}, timeouts={"write_timeout": 5, "unwind_timeout": 1})
async def test_stop_waits_for_the_cancelled_write_to_unwind(r):
    order, real = [], r.sim.write

    async def write(frame):
        order.append(("begin", frame))
        try:
            await real(frame)
        finally:
            await asyncio.sleep(0.01)  # cleaning up takes more than one turn of the loop
            order.append(("end", frame))

    r.sim.write = write
    await reach(r, 0)
    await r.finish()
    assert order.index(("end", START)) < order.index(("begin", STOP))


@scenario(timeouts={"write_timeout": 5, "unwind_timeout": 0.2})
async def test_a_write_that_will_not_unwind_delays_stop_only_briefly(r):
    real = r.sim.write

    async def stubborn(frame):
        if frame != START:
            return await real(frame)
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            try:
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                pass

    r.sim.write = stubborn
    task = asyncio.create_task(r.c.start())
    await r.until(lambda: r.c.start_attempted)
    r.c.request_stop()
    await asyncio.gather(task, return_exceptions=True)
    await r.until(lambda: r.stops())
    # Under the 500 ms limit, and too short for a second 200 ms wait.
    assert r.stops()[0]["since_stop_ms"] < 350


@scenario()
async def test_raw_stop_command_overtakes_too(r):
    await r.moving()
    await r.c.send(STOP)
    assert r.sim.commands == [START, STOP] and r.c.stop_result.confirmed


@scenario()
async def test_broken_output_does_not_stop_stop(r):
    def broken(*a, **k):
        raise OSError("broken")

    r.c._say_to = r.c._record_to = broken
    await r.moving()
    assert (await r.finish()).confirmed


@scenario()
async def test_stop_before_start_sends_nothing(r):
    r.c.owner_stop(time.monotonic())
    with pytest.raises(RunEnded, match="before the belt was started"):
        await r.c.start()
    await r.c.finish()
    assert r.sim.commands == [] and r.c.stop_result is None


@scenario(timeouts={"watch_time": 0.2})
async def test_cancelling_the_caller_does_not_cut_stop_short(r):
    await r.moving()
    finishing = asyncio.create_task(r.c.finish())
    for _ in range(3):
        await asyncio.sleep(0.001)
        finishing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await finishing
    assert r.c.stop_result.confirmed


@scenario()
async def test_recorded_delay_counts_from_the_owners_action(r):
    await r.moving()
    r.c.owner_stop(time.monotonic() - 0.2)
    await r.c.finish()
    assert r.stops()[0]["since_stop_ms"] >= 200


# --- Stop is repeated until it is accepted ---


@pytest.mark.parametrize("fault", ["write_errors", "hangs"])
def test_a_stop_that_cannot_be_written_is_repeated(fault):
    async def main():
        async with Rig(**{fault: {STOP: 2}}, timeouts={"stop_try_timeout": 0.1}) as r:
            await r.moving()
            assert (await r.finish()).confirmed and not r.c.stop_trouble
            stops = r.stops()
            assert len(stops) == 3 and "since_stop_ms" in stops[0] and "repeat" not in stops[0]
            assert all(e["repeat"] is True and "since_stop_ms" not in e for e in stops[1:])

    asyncio.run(main())


@scenario(ignores_stop=2, timeouts={"stop_try_timeout": 0.1})
async def test_an_ignored_stop_is_repeated_until_the_belt_stands_still(r):
    await r.moving()
    assert (await r.finish()).confirmed
    assert r.sim.commands.count(STOP) == 3
    seems = [i for i, s in enumerate(r.said) if s.startswith(SEEMS)]
    assert len(seems) == 1 and sum(s.startswith("-> stop") for s in r.said[:seems[0]]) == 3


@pytest.mark.parametrize(
    "faults",
    [
        {"ignores_stop": 999}, {"quiet_on_stop": {"state"}},
        {"write_errors": {STOP: 999}}, {"hangs": {STOP: 999}},
        {"countdown": 999, "countdown_ignores_stop": True},
    ],
    ids=["runs on", "no state", "write errors", "hangs", "countdown runs on"],
)
def test_unconfirmed_stop_advises_the_plug_again_and_again(faults):
    async def main():
        async with Rig(unplug=3, timeouts={"plug_interval": 0.15, "stop_try_timeout": 0.02}, **faults) as r:
            await r.c.start()
            if "countdown" not in faults:
                await r.until(lambda: r.c._speed)
            result = await r.finish()
            assert not result.confirmed and "connection dropped" in result.detail
            assert r.said.count(PULL_THE_PLUG) == 3 and "not confirmed within" in r.c.stop_trouble
            assert len(r.stops()) > 3  # went on in between
            assert not any(s.startswith(SEEMS) for s in r.said)

    asyncio.run(main())


@scenario(ignores_stop=9999, timeouts={"plug_interval": 0.05, "stop_try_timeout": 0.02})
async def test_confirmed_only_after_the_advice_is_still_trouble(r):
    await r.moving()
    r.c.request_stop()
    await r.until(lambda: PULL_THE_PLUG in r.said)
    r.sim.ignores_stop = 0
    await r.c.finish()
    assert r.c.stop_result.confirmed and "not confirmed within" in r.c.stop_trouble


@scenario(ignores_stop=9999, unplug=1, timeouts={"plug_interval": 0.2, "stop_grace": 0})
async def test_ctrl_c_again_while_stop_is_repeated(r):
    await r.moving()
    r.c.owner_stop(time.monotonic())
    began = time.monotonic()
    written, cut_off = 0, False  # the first Stop serves the press above and the first one below
    while PULL_THE_PLUG not in r.said:  # pressing again and again does not put the advice off
        assert time.monotonic() - began < 2
        n = len(r.sim.writes)
        r.c.owner_stop(time.monotonic())
        await r.until(lambda: not r.c._stop_due or not r.sim.connected)
        if r.c._stop_due:
            cut_off = True  # the advice came, and the plug was pulled, before this press was written
            break
        assert r.sim.writes[n] == STOP
        written += 1
        await asyncio.sleep(0.01)
    await r.c.finish()
    timed = [e["since_stop_ms"] for e in r.stops() if "since_stop_ms" in e]
    # A write that was about to begin as the connection dropped is still recorded.
    assert len(timed) == written or (cut_off and len(timed) == written + 1)
    assert max(timed) < 500


@scenario(timeouts={"watch_time": 0.3})
async def test_ctrl_c_again_during_the_watch(r):
    await r.moving()
    r.c.owner_stop(time.monotonic())
    await r.until(lambda: r.c._watching)
    assert not any(s.startswith(NOT_AGAIN) for s in r.said)
    r.c.owner_stop(time.monotonic())
    (told,) = [s for s in r.said if s.startswith(NOT_AGAIN)]
    assert "reports: ended" in told and "If the belt moves, pull the power plug" in told
    await r.c.finish()
    assert r.c.stop_result.confirmed and not r.c.stop_trouble and len(r.stops()) == 1
    assert sum(s.startswith(SEEMS) for s in r.said) == 1


@scenario(unplug=2, timeouts={"watch_time": 60, "fresh_for": 0.2, "plug_interval": 0.4})
async def test_ctrl_c_during_the_watch_of_a_treadmill_that_went_silent(r):
    await r.moving()
    r.c.owner_stop(time.monotonic())
    await r.until(lambda: r.c._watching)
    assert PULL_THE_PLUG not in r.said
    r.sim.quiet.add("state")
    r.c.owner_stop(time.monotonic())
    await asyncio.sleep(0.05)
    assert len(r.stops()) == 1  # the last report still counts
    await r.until(lambda: len(r.stops()) == 2)
    r.c.owner_stop(time.monotonic())
    await r.until(lambda: len(r.stops()) == 3)
    assert "since_stop_ms" in r.stops()[2]
    await r.c.finish()
    assert r.said.count(PULL_THE_PLUG) == 2 and not r.c.stop_result.confirmed


@scenario(timeouts={"stop_try_timeout": 60}, hangs={STOP: 1})
async def test_ctrl_c_again_pushes_a_hanging_stop_aside(r):
    await r.moving()
    r.c.owner_stop(time.monotonic())
    await r.until(lambda: r.stops())
    r.c.owner_stop(time.monotonic())
    await r.c.finish()
    assert len(r.stops()) == 2 and r.stops()[1]["since_stop_ms"] < 500 and r.c.stop_result.confirmed


# --- not repeated while it is accepted ---


@scenario(stopping=9999, unplug=3, timeouts={"plug_interval": 0.15, "stop_try_timeout": 0.02})
async def test_stop_is_not_repeated_while_the_treadmill_is_stopping(r):
    await r.moving()
    r.c.owner_stop(time.monotonic())
    await r.until(lambda: any(s.startswith(ACCEPTED) for s in r.said))
    for _ in range(4):
        r.c.owner_stop(time.monotonic())
        await asyncio.sleep(0.02)
    assert sum(s.startswith(f"{NOT_AGAIN}, because the treadmill reports: stopping.") for s in r.said) == 4
    await r.c.finish()  # advised three times, then unplugged
    assert len(r.stops()) == 1 and r.said.count(PULL_THE_PLUG) == 3
    assert not any("sends Stop again" in s or s.startswith(SEEMS) for s in r.said)
    assert not r.c.stop_result.confirmed and "not confirmed within" in r.c.stop_trouble


@scenario(stopping=20, timeouts={"plug_interval": 0.05})
async def test_ended_after_the_advice_is_confirmed_but_trouble(r):
    await r.moving()
    assert (await r.finish()).confirmed
    assert PULL_THE_PLUG in r.said and "not confirmed within" in r.c.stop_trouble and len(r.stops()) == 1


@scenario(latency=0.05, timeouts={"stop_grace": 0.3, "learn_interval": 1})
async def test_quick_presses_wait_for_the_answer(r):
    await r.moving()
    r.c.owner_stop(time.monotonic())
    await r.until(lambda: r.stops())
    for _ in range(3):
        r.c.owner_stop(time.monotonic())
    await r.c.finish()
    assert len(r.stops()) == 1 and r.c.stop_result.confirmed and not r.c.stop_trouble


@pytest.mark.parametrize("fault", ["write_errors", "hangs", "ignores_stop"])
def test_a_quick_press_is_remembered_when_stop_is_not_accepted(fault):
    async def main():
        times = {"stop_grace": 0.3, "stop_try_timeout": 5, "retry_delay": 5}
        async with Rig(**{fault: 1 if fault == "ignores_stop" else {STOP: 1}}, timeouts=times) as r:
            await r.moving()
            r.c.owner_stop(time.monotonic())
            await r.until(lambda: r.stops())
            began = time.monotonic()
            await asyncio.sleep(0.1)
            pressed = time.monotonic()  # later than asked for when the computer is busy
            assert pressed - began < 0.28
            r.c.owner_stop(pressed)
            await r.until(lambda: len(r.stops()) == 2)
            assert 0.28 <= time.monotonic() - began < 2
            assert r.stops()[1]["since_stop_ms"] >= (0.28 - (pressed - began)) * 1000
            await r.c.finish()
            assert len(r.stops()) == 2 and r.c.stop_result.confirmed

    asyncio.run(main())


@scenario(timeouts={"retry_delay": 0.3})
async def test_a_failed_write_that_arrived_after_all_is_not_repeated(r):
    real = r.sim.write

    async def write(frame):
        await real(frame)
        if frame == STOP:
            raise OSError("no confirmation")

    await r.moving()
    r.sim.write = write
    assert (await r.finish()).confirmed and len(r.stops()) == 1


@scenario(base={"watch_time": 0.3}, latency=0.2, tick=0.05)
async def test_the_default_times_allow_for_an_answer_after_a_failed_write(r):
    real = r.sim.write

    async def write(frame):
        await real(frame)
        if frame == STOP:
            raise OSError("no confirmation")

    await r.moving()
    r.sim.write = write
    assert (await r.finish()).confirmed and len(r.stops()) == 1 and not r.c.stop_trouble


@scenario(stopping=0, timeouts={"poll_interval": 60})
async def test_a_state_that_lags_behind_stop_is_asked_for_again(r):
    real, lagging = r.sim.status_frame, [status(0x03)]

    def status_frame():
        asked = r.sim.writes[-1] == STATUS_QUESTION and STOP in r.sim.writes
        return lagging.pop() if asked and lagging else real()

    await r.moving()
    r.sim.status_frame = status_frame
    assert (await r.finish()).confirmed
    assert not lagging and len(r.stops()) == 1 and not r.c.stop_trouble


@scenario(ignores_stop=1, timeouts={"poll_interval": 60, "stop_try_timeout": 0.2, "stop_grace": 0.05})
async def test_an_echo_or_an_answer_to_an_older_question_is_no_acceptance(r):
    await r.moving()
    r.sim.quiet.add("state")
    n = r.sim.writes.count(STATUS_QUESTION)
    r.c._ask_now()
    await r.until(lambda: r.sim.writes.count(STATUS_QUESTION) > n)
    r.c.request_stop()
    await r.until(lambda: r.stops() and r.sim.writes[-1] == STATUS_QUESTION)
    r.sim.send("fff1", STOP)
    r.sim.send("fff1", status(0x04))  # asked for before Stop
    assert not r.c._accepted()
    await r.until(lambda: len(r.stops()) == 2)
    assert not any(s.startswith(ACCEPTED) for s in r.said)
    r.sim.quiet.clear()


@pytest.mark.parametrize("units", [None, 0, 100])
def test_ended_confirms_whatever_the_speed_is(units):
    async def main():
        async with Rig(timeouts={"watch_time": 0.1}) as r:
            await r.moving()
            r.sim.quiet.add("speed")
            r.c.request_stop()
            await r.until(lambda: r.c._watching)
            for _ in range(3):
                if units is not None:
                    r.sim.send("2acd", data(units))
            await r.c.finish()
            assert r.c.stop_result.confirmed and not r.c.stop_trouble and len(r.stops()) == 1
            assert r.c.stop_result.detail == "the treadmill reports: ended, for 0.1 s"

    asyncio.run(main())


@scenario(timeouts={"watch_time": 0.3})
async def test_a_break_in_the_resting_state_begins_the_watch_again(r):
    await r.moving()
    r.c.request_stop()
    await r.until(lambda: r.c._watching)
    await asyncio.sleep(0.15)
    r.sim.send("fff1", status(0x04))
    broken = time.monotonic()
    await r.c.finish()
    assert time.monotonic() - broken >= 0.3
    assert r.c.stop_result.confirmed and len(r.stops()) == 1


@scenario(timeouts={"watch_time": 0.3})
async def test_silence_at_the_end_of_the_watch_does_not_confirm(r):
    await r.moving()
    r.c.request_stop()
    await r.until(lambda: r.c._watching)
    await asyncio.sleep(0.1)
    r.sim.quiet.add("state")  # the last report still counts as current when the watch is over
    await r.until(lambda: len(r.stops()) == 2)
    r.sim.quiet.clear()
    await r.c.finish()
    assert r.c.stop_result.confirmed and "stopped reporting" in r.c.stop_trouble


# --- what does not confirm Stop ---


@pytest.mark.parametrize("reported", [0x02, 0x03, 0x05, 0x06, 0x07, 0x0A, 0x63])
def test_states_that_do_not_confirm(reported):
    async def main():
        async with Rig(unplug=1, timeouts={"plug_interval": 0.1, "stop_try_timeout": 0.02}) as r:
            await r.moving()
            r.sim.status_frame = lambda: status(reported)
            assert not (await r.finish()).confirmed
            assert not any(s.startswith((SEEMS, ACCEPTED)) for s in r.said) and len(r.stops()) > 2

    asyncio.run(main())


@pytest.mark.parametrize("reported", [0x00, 0x01])
def test_states_that_confirm(reported):
    async def main():
        async with Rig() as r:
            await r.moving()
            real = r.sim.halt
            r.sim.halt = lambda _state: real(reported)
            assert (await r.finish()).confirmed

    asyncio.run(main())


@scenario(tick=60, learn=False, timeouts={"poll_interval": 60, "stop_try_timeout": 0.02})
async def test_reports_from_before_stop_do_not_confirm_it(r):
    r.sim.send("2acd", data(0))
    await r.c.learn()
    await r.c.start()
    r.sim.send("fff1", status(0x00))  # stands still, as far as anybody knows
    r.sim.quiet_on_stop = {"state"}
    r.c.request_stop()
    await r.until(lambda: len(r.stops()) == 2)
    r.sim.quiet_on_stop, r.sim.quiet = set(), set()
    assert not any(s.startswith((SEEMS, ACCEPTED)) for s in r.said)
    await r.until(lambda: any(s.startswith(ACCEPTED) for s in r.said))
    r.sim._end()
    r.c._ask_now()
    await r.c.finish()  # without any report of the speed
    assert r.c.stop_result.confirmed


@scenario(timeouts={"stop_try_timeout": 0.05})
async def test_a_question_that_was_not_written_was_not_asked(r):
    await r.moving()
    r.sim.write_errors[STATUS_QUESTION] = 9999
    r.c.request_stop()
    await r.until(lambda: r.stops())
    after = len(r.entries)
    await r.until(lambda: any(e["kind"] == "write-failed" for e in r.entries[after:]))
    r.sim.send("fff1", status(0x00))  # late: the answer to a question from before Stop
    r.sim.send("2acd", data(0))
    n = len(r.stops())
    await r.until(lambda: len(r.stops()) > n + 1)
    assert not any(s.startswith(SEEMS) for s in r.said)
    r.sim.write_errors.clear()


def test_no_question_starts_while_a_repeated_stop_waits_for_an_old_write():
    class Stubborn(SimulatedTreadmill):
        """After the first Stop, one question's write ignores being cancelled, and later ones hang."""

        stuck = overlapped = False
        open = 0  # later questions being written
        release = None

        async def write(self, frame):
            if frame != STATUS_QUESTION or STOP not in self.writes or self.release.is_set():
                self.overlapped |= frame == STOP and self.open > 0
                return await super().write(frame)
            self.writes.append(frame)
            if self.stuck:
                self.open += 1
                try:
                    await self.release.wait()
                finally:
                    self.open -= 1
            self.stuck = True
            while not self.release.is_set():
                try:
                    await self.release.wait()
                except asyncio.CancelledError:
                    pass

    async def main():
        sim = Stubborn(tick=0.01, latency=0.002, ignores_stop=1)
        sim.release = asyncio.Event()
        # The question is given up on (0.2 + 0.3 s) while the second Stop (0.3 + 0.3 s) still waits for it.
        times = {"question_timeout": 0.2, "unwind_timeout": 0.3, "stop_try_timeout": 0.3}
        async with Rig(sim=sim, timeouts=times) as r:
            await r.moving()
            r.c.request_stop()
            await r.until(lambda: sim.stuck)
            r.c._ask_soon = True  # so the next question is due at once
            await r.until(lambda: len(r.stops()) == 2 and sim.commands.count(STOP) == 2)
            sim.release.set()
            await r.c.finish()
            assert not sim.overlapped and r.c.stop_result.confirmed

    asyncio.run(main())


# --- the watch after Stop seemed to have worked ---


NEW_STARTS = {
    "running": ("fff1", status(0x03)), "countdown": ("fff1", status(0x02)), "training countdown": ("2ad3", b"\x00\x0e"),
    "training running": ("2ad3", b"\x00\x0d"), "machine started": ("2ada", b"\x04"), "set speed": ("2acd", data(50)),
}


@pytest.mark.parametrize("while_stopping", [False, True])
@pytest.mark.parametrize("how", NEW_STARTS)
def test_a_new_start_after_stop_was_accepted(how, while_stopping):
    async def main():
        async with Rig(timeouts={"watch_time": 0.3}, stopping=30 if while_stopping else 1) as r:
            await r.moving()
            r.c.request_stop()
            await r.until(r.c._accepted if while_stopping else lambda: r.c._watching)
            await r.until(lambda: r.c._zero_since_accepted)
            assert PULL_THE_PLUG not in r.said and len(r.stops()) == 1
            n = len(r.sim.writes)
            r.sim.send(*NEW_STARTS[how])
            assert PULL_THE_PLUG in r.said
            await r.until(lambda: len(r.stops()) == 2)
            assert r.sim.writes[n] == STOP and "since_stop_ms" in r.stops()[1]
            await r.c.finish()
            assert len(r.stops()) == 2
            assert r.c.stop_result.confirmed and "after Stop was accepted" in r.c.stop_trouble

    asyncio.run(main())


@scenario(stopping=9999, timeouts={"poll_interval": 5})
async def test_each_further_new_start_is_stopped_again(r):
    await r.moving()
    r.c.request_stop()
    for n in (1, 2, 3):
        await r.until(r.c._accepted)
        assert len(r.stops()) == n
        r.sim.send("2ad3", b"\x00\x0d")
        r.sim.send("2ada", b"\x04")  # the same start, so not another Stop
        await r.until(lambda: len(r.stops()) == n + 1)
    await r.until(r.c._accepted)
    r.sim._end()
    r.c._ask_now()


@scenario(**QUIET, timeouts={"poll_interval": 0.02})
async def test_a_set_speed_that_lags_behind_the_state_is_no_new_start(r):
    await started(r, None)
    r.c.request_stop()
    await r.until(r.c._accepted)
    for units in (100, 100, 50, 100):  # the last one before was 0, but from before Stop
        r.sim.send("2acd", data(units))
    r.sim._end()
    await r.c.finish()
    assert len(r.stops()) == 1 and r.c.stop_result.confirmed and not r.c.stop_trouble


@scenario(**QUIET, timeouts={"poll_interval": 0.02})
async def test_a_set_speed_that_lags_behind_a_second_stop_is_no_new_start(r):
    await started(r, None)
    r.c.request_stop()
    await r.until(r.c._accepted)
    r.sim.send("2acd", data(0))
    r.sim.send("2ada", b"\x04")
    await r.until(lambda: len(r.stops()) == 2)
    await r.until(r.c._accepted)
    for _ in range(3):  # the 0 was from before the second Stop
        r.sim.send("2acd", data(100))
    r.sim._end()
    await r.c.finish()
    assert len(r.stops()) == 2 and r.c.stop_result.confirmed


@scenario(timeouts={"watch_time": 0.3})
async def test_the_watch_begins_again_after_a_new_start_was_stopped(r):
    await r.moving()
    r.c.request_stop()
    await r.until(lambda: r.c._watching)
    await asyncio.sleep(0.2)
    r.sim.send("2ada", b"\x04")  # the state goes on saying ended
    await r.until(lambda: len(r.stops()) == 2)
    stopped_again = time.monotonic()
    await r.c.finish()
    assert time.monotonic() - stopped_again >= 0.28
    assert r.c.stop_result.confirmed and len(r.stops()) == 2


@scenario(latency=0.05, timeouts={"stop_grace": 0.4, "learn_interval": 1, "poll_interval": 60})
async def test_a_remembered_press_adds_no_stop_to_the_one_for_a_new_start(r):
    await r.moving()
    r.c.owner_stop(time.monotonic())
    await r.until(lambda: r.stops())
    r.c.owner_stop(time.monotonic())
    assert r.c._press_timer
    await r.until(r.c._accepted)
    assert r.c._press_timer
    r.sim.quiet.add("state")  # the second Stop is not answered before the press would be due
    r.sim.send("2ada", b"\x04")
    await r.until(lambda: len(r.stops()) == 2)
    await asyncio.sleep(0.45)
    assert len(r.stops()) == 2
    r.sim.quiet.clear()
    r.c._ask_now()
    await r.c.finish()
    assert len(r.stops()) == 2 and r.c.stop_result.confirmed


@scenario(moves_after_stop=8, timeouts={"watch_time": 0.5})
async def test_a_belt_that_starts_again_by_itself_is_stopped_again(r):
    await r.moving()
    assert (await r.finish()).confirmed and r.sim.commands.count(STOP) == 2
    assert "after Stop was accepted" in r.c.stop_trouble and PULL_THE_PLUG in r.said


@pytest.mark.parametrize("while_stopping", [False, True])
def test_a_state_that_is_no_longer_reported_after_acceptance(while_stopping):
    async def main():
        times = {"watch_time": 0.6, "fresh_for": 0.15, "plug_interval": 0.3, "stop_try_timeout": 0.05}
        async with Rig(unplug=2, timeouts=times, stopping=9999 if while_stopping else 1) as r:
            await r.moving()
            r.c.request_stop()
            await r.until(r.c._accepted if while_stopping else lambda: r.c._watching)
            assert PULL_THE_PLUG not in r.said and len(r.stops()) == 1
            r.sim.quiet.add("state")
            await r.c.finish()
            assert not r.c.stop_result.confirmed and "stopped reporting" in r.c.stop_trouble
            assert r.stops()[-1].get("repeat") is True and PULL_THE_PLUG in r.said

    asyncio.run(main())


@pytest.mark.parametrize("how", ["paused", "silent"])
def test_losing_the_accepted_state_advises_the_plug_at_once(how):
    async def main():
        async with Rig(timeouts={"watch_time": 0.5, "fresh_for": 0.2, "plug_interval": 60}) as r:
            await r.moving()
            r.c.request_stop()
            await r.until(lambda: r.c._watching)
            assert PULL_THE_PLUG not in r.said
            if how == "paused":
                r.sim.state = 0x0A
            else:
                r.sim.quiet.add("state")
            await r.until(lambda: len(r.stops()) == 2)
            assert r.said.count(PULL_THE_PLUG) == 1
            r.sim.quiet.clear()
            await r.c.finish()
            assert r.c.stop_result.confirmed and r.c.stop_trouble

    asyncio.run(main())


@scenario(unplug=1, timeouts={"watch_time": 2, "plug_interval": 0.2})
async def test_the_plug_advice_resumes_when_ended_goes_back_to_stopping(r):
    await r.moving()
    r.c.request_stop()
    await r.until(lambda: r.c._watching)
    assert PULL_THE_PLUG not in r.said
    r.sim.state = 0x04  # for good
    await r.c.finish()
    assert PULL_THE_PLUG in r.said and len(r.stops()) == 1
    assert not r.c.stop_result.confirmed and "not confirmed within" in r.c.stop_trouble


@scenario(timeouts={"watch_time": 0.3})
async def test_paused_during_the_watch_is_not_confirmed_any_more(r):
    await r.moving()
    r.c.request_stop()
    await r.until(lambda: r.c._watching)
    r.sim.state = 0x0A
    await r.until(lambda: len(r.stops()) == 2)
    await r.c.finish()
    assert r.c.stop_result.confirmed and "reported: paused" in r.c.stop_trouble


@scenario(timeouts={"watch_time": 60})
async def test_a_drop_during_the_watch_is_not_confirmed(r):
    await r.moving()
    r.c.request_stop()
    await r.until(lambda: r.c._watching)
    r.sim.drop()
    await r.c.finish()
    assert not r.c.stop_result.confirmed


@pytest.mark.parametrize("step", range(3))
def test_a_drop_ends_the_run_and_attempts_stop(step):
    async def main():
        async with Rig(timeouts={"answer_timeout": 5}) as r:
            task = await reach(r, step)
            r.sim.silent |= {START, SPEED}
            r.sim.drop()
            with pytest.raises(RunEnded, match="dropped"):
                await task
            await r.c.finish()
            assert r.sim.commands[-1] == STOP and not r.c.stop_result.confirmed

    asyncio.run(main())


# --- too fast ---

@scenario(speed_factor=1.6, timeouts={"too_fast_time": 0.05})
async def test_a_belt_that_is_too_fast_is_stopped(r):
    await r.c.start()
    await r.c.set_speed(2.0)
    await r.until(lambda: r.stops())
    assert "the treadmill is set to 3.1 km/h, but 2.0 km/h was asked for" in r.c.end_reason
    assert not r.c.stopped_by_owner


@scenario(**QUIET, timeouts={"too_fast_time": 0.05, "fresh_for": 60})
async def test_before_a_speed_was_asked_for_the_reference_is_the_lowest(r):
    await started(r, None)
    r.sim.send("2acd", data(118))  # 1.90 km/h: exactly 0.3 above is allowed
    assert r.c._too_fast_timer is None
    r.sim.send("2acd", data(119))  # 1.92
    await r.until(lambda: r.c._ended.is_set())
    assert "1.9 km/h, but 1.6 km/h" in r.c.end_reason


@scenario(**QUIET, cap=2.0, timeouts={"fresh_for": 60})
async def test_the_reference_is_the_speed_after_the_cap(r):
    await started(r, 5.0)
    r.sim.send("2acd", data(144))  # 2.32 km/h
    assert r.c._too_fast_timer is not None
    r.sim.send("2acd", data(143))  # 2.30
    assert r.c._too_fast_timer is None


@scenario(**QUIET, timeouts={"fresh_for": 60})
async def test_slowing_down_is_not_too_fast_but_staying_there_is(r):
    await started(r, 8.0)
    r.sim.send("2acd", data(500))  # 8.05 km/h
    await r.c.set_speed(1.6)
    r.sim.send("2acd", data(500))
    timer = r.c._too_fast_timer
    for speed in (490, 480, 475, 470):  # each 0.1 km/h slower begins the 3 s again
        before, timer = timer, None
        r.sim.send("2acd", data(speed))
        timer = r.c._too_fast_timer
        assert (timer is not before) == (speed != 475), speed
    for speed in (470, 480, 465, 490):  # does not get any slower
        r.sim.send("2acd", data(speed))
        assert r.c._too_fast_timer is timer
    await r.c.set_speed(1.6)  # the same again changes nothing
    assert r.c._too_fast_timer is timer
    r.c._too_fast()
    assert "7.9 km/h, but 1.6 km/h" in r.c.end_reason


@scenario(**QUIET, timeouts={"fresh_for": 60})
async def test_a_higher_request_ends_too_fast_when_it_fits(r):
    await started(r, 1.6)
    r.sim.send("2acd", data(160))  # 2.57 km/h
    assert r.c._too_fast_timer
    await r.c.set_speed(2.4)
    assert r.c._too_fast_timer is None


@scenario(**QUIET, timeouts={"fresh_for": 60})
async def test_a_lower_request_begins_the_time_again(r):
    await started(r, 5.0)
    r.sim.send("2acd", data(340))
    timer = r.c._too_fast_timer
    assert timer
    await r.c.set_speed(1.6)
    assert r.c._too_fast_timer is None and timer.cancelled()
    r.sim.send("2acd", data(340))
    assert r.c._too_fast_timer not in (None, timer)


@scenario(**QUIET, timeouts={"fresh_for": 60})
async def test_a_belt_that_slows_down_slowly_is_not_too_fast(r):
    await started(r, 8.0)
    r.sim.send("2acd", data(500))  # 8.05 km/h
    await r.c.set_speed(1.6)
    timer = None
    for speed in range(490, 118, -10):  # each report begins the 3 s again, however many there are
        r.sim.send("2acd", data(speed))
        assert r.c._too_fast_timer not in (None, timer), speed
        timer = r.c._too_fast_timer
    r.sim.send("2acd", data(118))  # within the limit
    assert r.c._too_fast_timer is None
    r.c.check_running()


@scenario()
async def test_a_speed_that_is_no_longer_reported_ends_the_run(r):
    await r.moving()
    r.sim.quiet.add("speed")
    r.c._fresh_for = 0.1
    await r.until(lambda: r.c._ended.is_set())
    assert "no longer reports the speed it is set to" in r.c.end_reason
    r.sim.quiet.clear()
    r.c._fresh_for = 1
    await r.c.finish()
    assert r.sim.commands == [START, STOP] and not r.c.stopped_by_owner


# --- the treadmill ends the run by itself ---


@pytest.mark.parametrize(
    "channel, raw, name",
    [
        ("fff1", status(0x05), "error"), ("fff1", status(0x06), "stopped by the safety key"),
        ("fff1", status(0x00), "idle"), ("fff1", status(0x01), "ended"), ("fff1", status(0x04), "stopping"),
        ("fff1", status(0x0A), "paused"), ("2ada", b"\x03", "stopped by the safety key"),
        ("2ada", b"\x02\x01", "stopping"), ("2ada", b"\x02\x02", "paused"),
    ],
)
def test_the_treadmill_ending_by_itself_ends_the_run(channel, raw, name):
    async def main():
        async with Rig() as r:
            await r.moving()
            r.sim.send(channel, raw)
            with pytest.raises(RunEnded, match=f"without a command from this app: {name}$"):
                r.c.check_running()
            await r.c.finish()
            assert r.sim.commands == [START, STOP] and not r.c.stopped_by_owner

    asyncio.run(main())


@scenario(countdown=9999)
async def test_a_resting_state_from_before_the_belt_was_active_does_not_count(r):
    r.sim.quiet.add("state")
    r.c._state_timeout = 0.05
    await r.c.start()
    for channel, raw in (("fff1", status(0x00)), ("fff1", status(0x04)), ("2ada", b"\x02\x01")):
        r.sim.send(channel, raw)
    r.c.check_running()
    r.sim.quiet.clear()
    r.sim.send("fff1", status(0x02))  # active now
    r.sim.send("fff1", status(0x00))
    with pytest.raises(RunEnded):
        r.c.check_running()


@pytest.mark.parametrize(
    "channel, raw, name",
    [
        ("2ada", b"\x02\x01", "stopping"), ("fff1", status(0x04), "stopping"),
        ("2ada", b"\x02\x02", "paused"), ("fff1", status(0x0A), "paused"), ("fff1", status(0x05), "error"),
        ("2ada", b"\x03", "safety key"), ("fff1", status(0x06), "safety key"),
    ],
)
def test_after_a_speed_alone_any_other_end_ends_the_run_at_once(channel, raw, name):
    @scenario(timeouts={"state_timeout": 0.05, "poll_interval": 60})
    async def body(r):
        r.sim.quiet.add("state")
        await r.moving()
        assert r.c.state.code == 0x00 and r.c.was_active
        r.sim.send(channel, raw)
        with pytest.raises(RunEnded, match=name):
            r.c.check_running()
        r.sim.quiet.clear()

    body()


# The treadmill is only asked when the app wants it at once: the next regular question is a minute away.
LATE = dict(**QUIET, stopping=0, timeouts={"state_timeout": 0.02, "poll_interval": 60, "late_rest_time": 0.15})
RESTING = [0x00, 0x01]


async def only_a_speed(r, units=100):
    """Started, and a set speed was reported, but no state since; returns how many questions were asked."""
    r.sim.send("2acd", data(0))
    await r.c.learn()
    r.sim.quiet.add("state")
    await r.c.start()
    await asyncio.sleep(0.02)
    r.sim.send("2acd", data(units))
    return questions(r)


def questions(r):
    return r.sim.writes.count(STATUS_QUESTION)


def late(body):
    """The test `body(r, state)` for each resting state."""

    @pytest.mark.parametrize("state", RESTING)
    def test(state):
        @scenario(**LATE)
        async def with_state(r):
            await body(r, state)

        with_state()

    test.__name__ = body.__name__
    return test


@late
async def test_a_late_resting_report_does_not_end_a_good_run(r, state):
    asked = await only_a_speed(r)
    r.sim.send("fff1", status(state))
    r.c.check_running()
    r.sim.send("fff1", status(0x03))
    await asyncio.sleep(0.25)
    r.c.check_running()
    assert r.sim.commands == [START] and questions(r) == asked  # nothing left to find out
    r.sim.quiet.clear()
    r.sim.send("fff1", status(state))  # this one is the end, at once
    with pytest.raises(RunEnded, match="without a command from this app"):
        r.c.check_running()


@late
async def test_a_late_resting_report_and_then_silence_is_no_end(r, state):
    asked = await only_a_speed(r)
    r.sim.send("fff1", status(state))
    await asyncio.sleep(0.3)
    r.c.check_running()
    assert r.sim.commands == [START] and questions(r) == asked + 1
    r.sim.quiet.clear()
    r.sim.send("fff1", status(0x03))


@pytest.mark.parametrize("back_to_0", [False, True])
@pytest.mark.parametrize("state", RESTING)
def test_a_belt_that_never_became_active_is_stopped_after_the_time(state, back_to_0):
    @scenario(**LATE)
    async def body(r):
        await only_a_speed(r)
        began = time.monotonic()
        r.sim.running, r.sim.state = False, state
        r.sim.quiet.clear()
        r.sim.send("fff1", status(state))
        await asyncio.sleep(0.05)
        timer = r.c._rest_timer
        r.sim.send("2acd", data(0 if back_to_0 else 100))
        assert timer and r.c._rest_timer is timer  # the time does not begin again
        r.sim.send("fff1", status(state))
        r.c.check_running()
        await r.until(lambda: r.sim.commands == [START, STOP])
        assert time.monotonic() - began > 0.14
        assert "without a command from this app" in r.c.end_reason and not r.c.stopped_by_owner

    body()


@late
async def test_running_on_the_other_channels_does_not_show_that_a_resting_report_is_new(r, state):
    await only_a_speed(r)
    r.sim.send("2ad3", b"\x00\x0d")
    r.sim.send("2ada", b"\x04")
    r.sim.send("fff1", status(state))
    r.c.check_running()
    r.sim.running, r.sim.state = False, state
    r.sim.quiet.clear()
    await r.until(lambda: r.sim.commands == [START, STOP])


@late
async def test_without_a_set_speed_a_resting_report_never_ends_the_run(r, state):
    asked = await only_a_speed(r, units=0)
    r.sim.send("fff1", status(state))
    await asyncio.sleep(0.25)
    r.sim.send("fff1", status(state))
    r.c.check_running()
    assert r.sim.commands == [START] and questions(r) == asked
    r.sim.quiet.clear()


@scenario(**LATE)
async def test_a_run_that_ended_meanwhile_gets_no_question_for_that_time(r):
    await only_a_speed(r)
    r.sim.quiet.clear()
    assert r.c._rest_timer
    assert (await r.finish()).confirmed and r.c._rest_timer is None
    asked = questions(r)
    r.sim.send("2acd", data(100))
    await asyncio.sleep(0.25)
    assert questions(r) == asked and r.sim.commands == [START, STOP]


@pytest.mark.parametrize("active", [False, True])
def test_a_pause_is_always_somebody_elses(active):
    async def main():
        async with Rig(countdown=0 if active else 9999, timeouts={"state_timeout": 0.05}) as r:
            await r.c.start()
            r.sim.send("fff1", status(0x0A))
            with pytest.raises(RunEnded, match="without a command from this app: paused"):
                r.c.check_running()
            await r.c.finish()
            assert r.sim.commands == [START, STOP]

    asyncio.run(main())


@scenario()
async def test_a_second_start_is_refused_at_the_write_point(r):
    await r.moving()
    with pytest.raises(CannotStart, match="already sent"):
        await r.c.start()
    with pytest.raises(CannotStart, match="already sent"):
        await r.c.send(START)
    assert r.sim.commands == [START]
    r.c.check_running()  # the run goes on
    await r.c.set_speed(2.0)


# --- a speed that is tried ---


@scenario(**QUIET, timeouts={"fresh_for": 60, "try_timeout": 0.05})
async def test_a_lower_speed_only_counts_once_it_was_taken_over(r):
    await started(r, 5.0)
    r.sim.send("2acd", data(310))
    problem = await r.c.try_speed(2.0, wanted=lambda: True)
    assert "reports no speed as its set speed" in problem
    r.sim.send("2acd", data(310))  # stays at the old speed
    assert r.c._too_fast_timer is None and r.c._asked_speed == 499  # what it is set to
    r.sim.send("2acd", data(330))  # 5.31 km/h: above both
    assert r.c._too_fast_timer
    trying = asyncio.create_task(r.c.try_speed(2.0, wanted=lambda: True))
    await r.until(lambda: len(r.sim.commands) == 4)
    r.sim.send("2acd", data(120))
    assert await trying is None and r.c._asked_speed == 200


@scenario(**QUIET, timeouts={"fresh_for": 60, "try_timeout": 0.1})
async def test_a_speed_that_was_shown_and_dropped_is_not_taken_over(r):
    await started(r, 5.0)
    shown = []
    trying = asyncio.create_task(r.c.try_speed(2.0, wanted=lambda: True, taken=lambda: shown.append(r.c.set_kmh)))
    await r.until(lambda: len(r.sim.commands) == 3)
    r.sim.send("2acd", data(120))
    await r.until(lambda: shown)
    r.sim.send("2acd", data(310))
    assert "dropped it again and reports 5.0 km/h" in await trying
    assert shown == [1.93] and r.c._asked_speed == 499


@scenario(**QUIET, timeouts={"fresh_for": 60, "try_timeout": 0.05, "too_fast_time": 0.05})
async def test_a_speed_that_was_given_up_does_not_allow_that_speed_later(r):
    await started(r, None)
    r.sim.send("2acd", data(100))
    assert await r.c.try_speed(5.6, wanted=lambda: True)
    assert r.c._asked_speed == 161
    r.sim.send("2acd", data(350))  # 5.6 km/h after all, unasked
    await r.until(lambda: r.stops())
    assert "set to 5.6 km/h, but 1.6 km/h was asked for" in r.c.end_reason


@scenario(**QUIET, timeouts={"fresh_for": 60, "try_timeout": 0.05})
async def test_giving_up_neither_raises_the_reference_nor_goes_below_the_slowest(r):
    await started(r, None)
    assert r.c._speed == 0
    await r.c.try_speed(2.0, wanted=lambda: True)
    assert r.c._asked_speed == 160
    r.sim.send("2acd", data(300))  # 4.8 km/h: too fast already
    await r.c.try_speed(2.0, wanted=lambda: True)
    assert r.c._asked_speed == 200 and r.c._too_fast_timer


@scenario(hangs={SPEED: 1}, timeouts={"try_timeout": 5})
async def test_a_newer_speed_pushes_a_hanging_write_aside(r):
    await r.moving()
    wanted = [True]
    trying = asyncio.create_task(r.c.try_speed(2.0, wanted=lambda: wanted[0]))
    await r.until(lambda: len(r.sim.commands) == 2)
    wanted.clear(), wanted.append(False)
    r.c.poke()
    began = time.monotonic()
    with pytest.raises(Superseded):
        await trying
    assert time.monotonic() - began < 1
    with pytest.raises(Superseded):  # the write point refuses it too
        await r.c.try_speed(2.0, wanted=lambda: False)
    assert len(r.sim.commands) == 2
    # It was recorded as a command, so the recording must also say that its write was given up.
    failed = [(e["data"], e["error"]) for e in r.entries if e["kind"] == "write-failed"]
    assert failed == [(fitshow.target_speed(12), "a newer speed goes first")]
    r.c.check_running()


@scenario(cap=5.0, timeouts={"try_timeout": 0.05})
async def test_a_tried_speed_is_capped_too(r):
    await r.moving()
    await r.c.try_speed(9.0, wanted=lambda: True)
    assert r.sim.commands[-1] == fitshow.target_speed(31)


# --- the owner confirms the standstill ---


STAYS = dict(stopping=float("inf"), timeouts={"plug_interval": 0.1})


async def offered(r):
    r.c.has_standstill_key = True
    await r.moving()
    r.c.request_stop()
    await r.until(lambda: r.c.standstill_offered)


@scenario(**STAYS)
async def test_the_owner_ends_a_stop_that_is_never_confirmed(r):
    r.c.has_standstill_key = True
    await r.moving()
    r.c.confirm_standstill(time.monotonic())  # nobody asked
    r.c.request_stop()
    await r.until(r.c._accepted)
    early = time.monotonic()
    r.c.confirm_standstill(early)
    await r.until(lambda: r.c.standstill_offered)
    r.c.confirm_standstill(early)  # pressed before it was offered
    assert not r.c.standstill_confirmed
    assert NOT_CONFIRMED in r.said and OFFER_STANDSTILL in r.said and PULL_THE_PLUG not in r.said
    n = len(r.sim.writes)
    r.c.confirm_standstill(time.monotonic())
    await r.c.finish()
    await asyncio.sleep(0.1)
    assert len(r.sim.writes) == n and len(r.stops()) == 1
    assert not r.c.stop_result.confirmed and "You confirmed" in r.c.stop_result.detail


@scenario(**STAYS)
async def test_nothing_is_written_after_the_confirmation_not_even_a_hanging_question(r):
    r.sim.hangs[STATUS_QUESTION] = 0
    await offered(r)
    r.c._question_timeout = 60
    r.sim.hangs[STATUS_QUESTION] = 1
    await r.until(lambda: not r.sim.hangs[STATUS_QUESTION])
    n, writing = len(r.sim.writes), r.c._writing
    r.c.confirm_standstill(time.monotonic())
    r.sim.send("2ada", b"\x04")  # not even for a new start
    r.c.owner_stop(time.monotonic())
    await r.c.finish()
    assert writing.cancelled() and len(r.sim.writes) == n


@pytest.mark.parametrize("raw", [("2ada", b"\x04"), ("2ad3", b"\x00\x0e"), ("2ad3", b"\x00\x01"),
                                 ("fff1", status(0x03)), ("fff1", status(0x00)), ("fff1", status(0x05))])
def test_the_key_is_withdrawn_when_anything_else_is_reported(raw):
    async def main():
        async with Rig(**STAYS) as r:
            await offered(r)
            r.sim.send(*raw)
            assert not r.c.standstill_offered
            r.c.confirm_standstill(time.monotonic())
            assert not r.c.standstill_confirmed
            r.c.has_standstill_key = False
            await r.until(r.c._accepted)
            r.sim._end()

    asyncio.run(main())


@scenario(stopping=float("inf"), timeouts={"plug_interval": 0.1, "fresh_for": 0.3, "stop_try_timeout": 0.05})
async def test_the_key_is_withdrawn_when_the_state_is_no_longer_reported(r):
    await offered(r)
    r.sim.quiet.add("state")
    await r.until(lambda: len(r.stops()) > 1)  # acceptance is lost, so Stop is sent again
    assert not r.c.standstill_offered
    r.sim.quiet.clear()
    await r.until(lambda: r.c.standstill_offered)  # accepted again
    r.c.confirm_standstill(time.monotonic())


@scenario(**STAYS, unplug=1)
async def test_without_a_keyboard_no_key_is_offered(r):
    await r.moving()
    await r.finish()
    assert PULL_THE_PLUG in r.said and NOT_CONFIRMED not in r.said and not r.c.standstill_confirmed


@scenario()
async def test_a_stop_before_start_is_written_when_that_is_asked_for(r):
    r.c.stop_without_start = True
    r.c.owner_stop(time.monotonic())
    await r.c.finish()
    assert r.sim.commands == [STOP] and r.c.stop_result.confirmed and r.c.stopped_by_owner


@scenario()
async def test_a_drop_is_recorded_once(r):
    r.sim.drop()
    r.c.on_drop()
    assert [e["kind"] for e in r.entries].count("disconnect") == 1


# --- a silent link ---


@scenario(base={**FAST, "fresh_for": 60}, timeouts={"silent_after": 0.15})
async def test_a_silent_link_is_told_once_and_stop_still_works(r):
    await r.moving()
    r.c.connection_works()
    await asyncio.sleep(0.3)
    assert not r.c.silent  # a report every 0.01 s
    r.sim.quiet |= {"state", "speed"}
    await r.until(lambda: r.c.silent)
    await asyncio.sleep(0.3)
    assert sum("no longer hears" in t for t in r.said) == 1
    r.sim.quiet.clear()
    await r.until(lambda: not r.c.silent)
    assert any("hears from the treadmill again" in t for t in r.said)
    r.sim.quiet |= {"state", "speed"}
    await r.until(lambda: r.c.silent)  # again
    r.c.owner_stop(time.monotonic())
    await r.until(lambda: STOP in r.sim.writes)
    r.sim.quiet.clear()
    kinds = [e["kind"] for e in r.entries if e["kind"] in ("silent", "heard-again")]
    assert kinds == ["silent", "heard-again", "silent"]


# --- a closed terminal ---


LETS_GO = dict(stopping=float("inf"), timeouts={"let_go_after": 0.3, "plug_interval": 0.1})


@pytest.mark.parametrize("closed_first", [True, False])
def test_with_nobody_there_it_lets_go_of_stopping(closed_first):
    @scenario(**LETS_GO)
    async def body(r):
        await r.moving()
        if closed_first:
            r.c.terminal_closed(time.monotonic())
        r.c.request_stop()
        await r.until(r.c._accepted)
        if not closed_first:
            await asyncio.sleep(0.5)
            assert not r.c.let_go  # somebody is there
        began = time.monotonic()
        r.c.terminal_closed(time.monotonic())
        await r.until(lambda: r.c.let_go)
        assert 0.25 < time.monotonic() - began < 1
        n = len(r.sim.writes)
        r.c.owner_stop(time.monotonic())
        r.sim.send("2ada", b"\x04")
        await r.c.finish()
        await asyncio.sleep(0.05)
        assert len(r.sim.writes) == n and len(r.stops()) == 1
        assert not r.c.stop_result.confirmed and "not confirmed" in r.c.stop_result.detail

    body()


@scenario(**LETS_GO)
async def test_a_rest_meanwhile_is_followed(r):
    await r.moving()
    r.c.terminal_closed(time.monotonic())
    r.c.request_stop()
    await r.until(r.c._accepted)
    await asyncio.sleep(0.1)
    r.sim._end()
    await r.c.finish()
    assert r.c.stop_result.confirmed and not r.c.let_go


@scenario(**LETS_GO)
async def test_the_time_begins_again_after_a_break(r):
    await r.moving()
    r.c.terminal_closed(time.monotonic())
    r.c.request_stop()
    await r.until(r.c._accepted)
    await asyncio.sleep(0.2)
    r.sim.send("fff1", status(0x00))
    began = time.monotonic()
    await r.until(lambda: r.c.let_go)
    assert time.monotonic() - began > 0.28


@scenario(ignores_stop=999, timeouts={"let_go_after": 0.05, "stop_try_timeout": 0.02})
async def test_it_does_not_let_go_while_stop_is_not_accepted(r):
    await r.moving()
    r.c.terminal_closed(time.monotonic())
    r.c.request_stop()
    await asyncio.sleep(0.3)
    assert not r.c.let_go and len(r.stops()) > 3
    r.sim.ignores_stop = 0


# --- treadmills that drop or ignore speeds ---


def drive(body, **faults):
    """Run `body(sim, sent)` on a bare simulator; `sent` collects (channel, bytes)."""

    async def main():
        sim, sent = SimulatedTreadmill(tick=0.02, latency=0.0, **faults), []
        await sim.connect(lambda: None)
        for channel in ("fff1", "2acd", "2ad3", "2ada"):
            await sim.subscribe(channel, lambda d, ch=channel: sent.append((ch, d)))
        await sim.write(START)
        await body(sim, sent)
        await sim.close()

    asyncio.run(main())


def speeds(sent):
    return [int.from_bytes(d[2:4], "little") for ch, d in sent if ch == "2acd"]


def test_countdown():
    async def body(sim, sent):
        assert sim.status_frame() == frame("51 02 05")
        await sim.write(fitshow.target_speed(20))
        await asyncio.sleep(0.05)
        await sim.write(START)  # does not begin it again
        while not sim.speed:
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.05)
        assert speeds(sent)[:6] == [0] * 5 + [100] and max(speeds(sent)) == 100
        signals = [(ch, d) for ch, d in sent if ch in ("2ad3", "2ada")]
        assert signals == [("2ad3", b"\x00\x01"), ("2ad3", b"\x00\x0e"), ("2ada", b"\x04"), ("2ad3", b"\x00\x0d")]
        assert sent.count(("fff1", fitshow.target_speed(20))) == 1  # echoed although dropped

    drive(body, countdown=5)


def test_stop_cancels_the_countdown():
    async def body(sim, sent):
        await sim.write(STOP)
        await asyncio.sleep(0.2)
        assert not sim.running and set(speeds(sent)) == {0} and ("2ada", b"\x04") not in sent
        assert sim.status_frame() == status(0x01)

    drive(body, countdown=5)


def test_ignored_speed():
    async def body(sim, sent):
        await sim.write(fitshow.target_speed(20))
        await asyncio.sleep(0.1)
        assert ("fff1", fitshow.target_speed(20)) in sent and max(speeds(sent)) == 100
        assert not any(d[:1] == b"\x05" for ch, d in sent if ch == "2ada")

    drive(body, ignores_speed=True)


def test_the_distance_grows_with_the_speed():
    async def body(sim, sent):
        await sim.write(fitshow.target_speed(20))  # 2 mph
        while sim.speed != 200:
            await asyncio.sleep(0.001)
        distance, elapsed = sim.distance, sim.elapsed
        while sim.elapsed < elapsed + 5:
            await asyncio.sleep(0.001)
        per_second = (sim.distance - distance) / (sim.elapsed - elapsed)
        assert per_second == pytest.approx(2 * 1609.344 / 3600)

    drive(body)


def test_stop_repeated_while_stopping_restarts_it_as_in_the_capture():
    async def body(sim, sent):
        while ("2ada", b"\x04") not in sent:
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.005)
        del sent[:]
        states = []
        for _ in range(4):
            await sim.write(STOP)
            states.append(sim.status_frame())
            await asyncio.sleep(0.02)
        while not sim.running:  # a Stop between that and its announcement would end it at once
            await sim.write(STOP)
            states.append(sim.status_frame())
            await asyncio.sleep(0.01)
        while ("2ada", b"\x04") not in sent:
            await asyncio.sleep(0.001)
        assert sim.running and set(states) == {status(0x04)} and set(speeds(sent)) == {100}
        signals = [d for ch, d in sent if ch == "2ad3"]
        assert signals.index(b"\x00\x0f") < signals.index(b"\x00\x0e") < signals.index(b"\x00\x0d")
        assert ("2ad3", b"\x00\x01") not in sent
        await sim.write(STOP)  # and this one ends it
        await asyncio.sleep(0.15)
        assert not sim.running and sim.status_frame() == status(0x01)
        assert speeds(sent)[-1] == 0 and sent.count(("2ada", b"\x04")) == 1

    drive(body, countdown=3, reports_set_speed=True, stopping=2, restarts_on_repeat=True)


def test_one_stop_ends_without_a_restart():
    async def body(sim, sent):
        while ("2ada", b"\x04") not in sent:
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.005)
        del sent[:]
        await sim.write(STOP)
        assert sim.status_frame() == status(0x04)
        await asyncio.sleep(0.2)
        assert sim.status_frame() == status(0x01) and not sim.running
        assert [d for ch, d in sent if ch == "2ad3"] == [b"\x00\x0f", b"\x00\x01"]
        assert speeds(sent)[:2] == [100, 100] and speeds(sent)[-1] == 0

    drive(body, countdown=3, reports_set_speed=True, stopping=2, restarts_on_repeat=True)


class Replays(SimulatedTreadmill):
    """After the first Stop, sends what the real treadmill sent then, up to its first sign of a new start."""

    def _answer_to(self, frame):
        first = frame == STOP and self.writes.count(STOP) == 1
        if first:
            self.quiet |= {"state", "speed"}
            asyncio.get_running_loop().create_task(self.replay())
            return None
        return super()._answer_to(frame)

    async def replay(self):
        entries = load_recording(CAPTURE)
        at = next(i for i, e in enumerate(entries) if e.get("bytes") == STOP.hex(" "))
        for e in entries[at:]:
            if e["kind"] in ("answer", "notification"):
                await asyncio.sleep(0.01)
                self.send(e["channel"], bytes.fromhex(e["bytes"]))
                if e["bytes"] == "00 0e":
                    self.stops_at_restart = self.writes.count(STOP)
                    self.quiet.clear()
                    return


def test_the_restart_in_the_real_capture_is_caught():
    async def main():
        sim = Replays(tick=0.01, latency=0.002)
        async with Rig(sim=sim) as r:
            await r.moving()
            assert (await r.finish()).confirmed
            assert sim.stops_at_restart == 1 and len(r.stops()) == 2
            assert PULL_THE_PLUG in r.said and "a start countdown" in r.c.stop_trouble

    asyncio.run(main())


# --- the simulated treadmill as the real one ---


def test_like_the_real_one():
    async def body(sim, sent):
        await asyncio.sleep(0.001)
        assert ("fff1", frame("53 01 03")) in sent and sim.status_frame() == frame("51 02 03")
        await sim.write(fitshow.target_speed(20))
        while not sim.running:
            await asyncio.sleep(0.001)
        assert speeds(sent) == [200, 100, 100]  # shown for a tick, then dropped
        await sim.write(fitshow.target_speed(15))
        while sim.elapsed < 3:
            await asyncio.sleep(0.001)
        # Byte for byte as in the recordings: speed, incline, elapsed time.
        assert sim.status_frame() == frame("51 03 0f 00 03 00 00 00 00 00 00 00 00 00")
        assert speeds(sent)[-1] == 150
        await sim.write(STOP)
        assert sim.status_frame() == frame("51 04 0f 00 03 00 00 00 00 00 00 00 00 00")
        await asyncio.sleep(0.05)
        assert sim.status_frame() == status(0x00) and speeds(sent)[-1] == 0
        assert sim.distance == 0 and not any(d[:1] == b"\x05" for ch, d in sent if ch == "2ada")

    drive(body, **cli.LIKE_REAL)


def test_it_can_stay_on_stopping():
    async def body(sim, sent):
        while not sim.running:
            await asyncio.sleep(0.001)
        await sim.write(STOP)
        await asyncio.sleep(0.3)
        assert sim.status_frame()[1:3] == b"\x51\x04" and ("2ad3", b"\x00\x0f") in sent
        assert sent.count(("2ad3", b"\x00\x01")) == 1  # only the one on subscribing

    drive(body, **cli.SIMULATED["stays-stopping"])


def test_the_simulated_belt_runs_on_without_a_connection():
    async def main():
        sim = SimulatedTreadmill(tick=0.01, latency=0.03, **{**cli.LIKE_REAL, "drops_after": 5, "refuses_after_drop": 1})
        drops, old, new = [], [], []
        await sim.connect(lambda: drops.append(1))
        await sim.subscribe("fff1", old.append)
        ticker = sim._ticker
        await sim.write(START)
        while not drops:
            await sim.write(STATUS_QUESTION)
            await asyncio.sleep(0.001)
        await sim.close()
        with pytest.raises(ConnectionError):
            await sim.connect(lambda: None)
        n, elapsed = len(old), sim.elapsed
        await sim.connect(lambda: drops.append(2))
        await sim.subscribe("fff1", new.append)
        await asyncio.sleep(0.1)
        assert sim._ticker is ticker and sim.running and sim.elapsed > elapsed
        assert new == [] and len(old) == n  # the answers still on their way at the drop
        assert drops == [1]
        await sim.write(STATUS_QUESTION)
        await asyncio.sleep(0.05)
        assert [fitshow.read_state(d).code for d in new] == [fitshow.RUNNING]

    asyncio.run(main())
