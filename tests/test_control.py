"""The write point and Stop, against a simulated treadmill."""

import asyncio
import time

import pytest

from treadmill import ftms
from treadmill.control import CommandFailed, Controller, RunEnded
from treadmill.recording import Recorder, load_recording
from treadmill.simulator import SPEED, SimulatedTreadmill

FAST = dict(
    write_timeout=0.1, answer_timeout=0.1, stop_try_timeout=0.1, standstill_timeout=0.2,
    unwind_timeout=0.05, retry_delay=0.001,
)
CONTROL, START, STOP, PAUSE = b"\x00", b"\x07", b"\x08\x01", b"\x08\x02"


class Rig:
    """A controller on a simulated treadmill, with what it recorded and said."""

    def __init__(self, cap=10.0, timeouts={}, **faults):
        self.sim = SimulatedTreadmill(**{"tick": 0.01, "latency": 0.002, **faults})
        self.entries, self.said = [], []
        self.c = Controller(self.sim, cap, record=self._record, say=self.said.append, **{**FAST, **timeouts})

    def _record(self, kind, channel=None, data=None, **extra):
        self.entries.append({"kind": kind, "channel": channel, "data": data, **extra})

    def commands(self):
        return [e["data"] for e in self.entries if e["kind"] == "command"]

    async def __aenter__(self):
        await self.sim.connect(self.c.on_drop)
        for channel in ("2ad9", "2acd", "2ad3", "2ada"):
            await self.sim.subscribe(channel, lambda d, ch=channel: self.c.on_data(ch, d))
        return self

    async def __aexit__(self, *exc):
        await self.c.finish()
        await self.sim.close()

    async def until(self, condition):
        async with asyncio.timeout(2):
            while not condition():
                await asyncio.sleep(0)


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


def test_all_five_commands_are_byte_exact_on_2ad9_in_the_recording(tmp_path):
    recorder = Recorder(tmp_path, simulated=True)

    async def main():
        async with Rig() as r:
            r.c._record_to = recorder.write
            await r.c.take_control()
            await r.c.start()
            await r.c.set_speed(1.0)
            await r.c.set_speed(10.0)
            await r.c.pause()
            r.c.request_stop()
            await r.c.finish()
            assert r.c.stop_result.confirmed
            return r.sim.writes

    writes = asyncio.run(main())
    assert recorder.close() is None
    entries = load_recording(recorder.path)
    recorded = [e["bytes"] for e in entries if e["kind"] == "command"]
    assert recorded == ["00", "07", "02 64 00", "02 e8 03", "08 02", "08 01"]
    assert [w.hex(" ") for w in writes] == recorded
    assert {e["channel"] for e in entries if e["kind"] in ("command", "answer")} == {"2ad9"}


# --- cap ---


@pytest.mark.parametrize(
    "cap, ask, written", [(10, 12, "02 e8 03"), (5, 12, "02 f4 01"), (5, 1e9, "02 f4 01"), (5, 5, "02 f4 01")]
)
def test_speed_is_capped(cap, ask, written):
    async def main():
        async with Rig(cap=cap) as r:
            await r.c.take_control()
            await r.c.start()
            await r.c.set_speed(ask)
            assert r.commands()[-1].hex(" ") == written
            assert any("lowered" in s for s in r.said) == (ask > cap)

    asyncio.run(main())


@scenario()
async def test_raw_over_cap_command_is_capped(r):
    await r.c.take_control()
    await r.c.start()
    await r.c.send(bytes.fromhex("02 b0 04"))
    assert r.sim.writes[-1] == bytes.fromhex("02 e8 03")
    assert any("lowered from 12" in s for s in r.said)


@scenario(write_errors={SPEED: 1})
async def test_retry_is_capped_too_and_told_once(r):
    await r.c.take_control()
    await r.c.start()
    await r.c.send(bytes.fromhex("02 ff ff"))
    assert r.sim.writes[2:] == [bytes.fromhex("02 e8 03")] * 2
    assert sum("lowered" in s for s in r.said) == 1


@scenario()
async def test_write_point_refuses_other_bytes(r):
    for raw in ("", "01", "03 0a 00", "08 03", "02 64", "02 63 00", "02 00 00"):
        with pytest.raises(ValueError):
            await r.c.send(bytes.fromhex(raw))
    assert r.sim.writes == [] and r.commands() == []


@pytest.mark.parametrize("cap", [10.1, 0.9, float("nan"), "5", True])
def test_controller_refuses_a_bad_cap(cap):
    with pytest.raises(ftms.LimitError):
        Controller(SimulatedTreadmill(), cap)


# --- refusals, silence, failed writes ---

STEPS = [(CONTROL, "take control"), (START, "start"), (SPEED, "set speed")]


async def steps(r):
    await r.c.take_control()
    await r.c.start()
    await r.c.set_speed(1.0)


def fails_at(key, name, says, tries, **faults):
    async def main():
        async with Rig(**faults) as r:
            with pytest.raises(CommandFailed, match=says) as e:
                await steps(r)
            assert name in str(e.value)
            with pytest.raises(RunEnded):
                await r.c.start()
            await r.c.finish()
            last = [w for w in r.sim.writes if w != STOP]
            assert [w[: len(key)] for w in last[-tries:]] == [key] * tries
            assert sum(w[: len(key)] == key for w in last) == tries
            # Nothing but Stop follows, and none is needed before start.
            assert r.sim.writes[len(last):] == ([] if key == CONTROL else [STOP])
            assert r.c.stop_result is None if key == CONTROL else r.c.stop_result.confirmed
            return r

    return asyncio.run(main())


@pytest.mark.parametrize("key, name", STEPS)
def test_refused(key, name):
    fails_at(key, name, "refused: operation failed", 1, refuse={key: 4})


@pytest.mark.parametrize("key, name", STEPS)
def test_unanswered_is_not_resent(key, name):
    fails_at(key, name, "not answered", 1, silent={key})


@pytest.mark.parametrize("fault", ["write_errors", "hangs"])
@pytest.mark.parametrize("key, name", STEPS)
def test_failing_write_gets_three_tries(key, name, fault):
    r = fails_at(key, name, "could not be written", 3, **{fault: {key: 9}})
    assert sum(e["kind"] == "write-failed" for e in r.entries) == 3


@scenario(write_errors={START: 2}, hangs={SPEED: 2})
async def test_third_try_can_succeed(r):
    await steps(r)
    assert r.sim.running


@scenario(timeouts={"write_timeout": 2, "answer_timeout": 2, "unwind_timeout": 2})
async def test_answer_before_the_write_returns(r):
    real = r.sim.write
    confirmed = []

    async def slow_confirmation(data):
        await real(data)
        await asyncio.sleep(0.02)
        confirmed.append(data)  # not reached when the next command cancels this write

    r.sim.write = slow_confirmation
    await steps(r)
    assert len(r.sim.writes) == 3 and confirmed == r.sim.writes


@scenario()
async def test_answer_while_a_timed_out_write_is_cancelled(r):
    real = r.sim.write

    async def answered_on_cancel(data):
        if data != START:
            return await real(data)
        try:
            await asyncio.sleep(60)
        finally:
            r.sim.send("2ad9", b"\x80\x07\x01")

    r.sim.write = answered_on_cancel
    await r.c.take_control()
    await r.c.start()
    assert r.commands() == [CONTROL, START]  # accepted, so not sent again
    assert not any(e["kind"] == "write-failed" for e in r.entries)


# --- Stop ---


async def reach(r, step):
    """Leave the run with `step` in flight; returns the unfinished command."""
    todo = [r.c.take_control, r.c.start, lambda: r.c.set_speed(1.0), r.c.pause]
    for command in todo[:step]:
        await command()
    before = len(r.sim.writes)
    task = asyncio.create_task(todo[step]())
    await r.until(lambda: len(r.sim.writes) > before)
    return task


@pytest.mark.parametrize("fault", ["silent", "hangs"])
@pytest.mark.parametrize("step, key", list(enumerate([CONTROL, START, SPEED, PAUSE])))
def test_stop_overtakes_a_command_in_flight_and_the_queue(step, key, fault):
    async def main():
        faults = {"silent": {key}} if fault == "silent" else {"hangs": {key: 9}}
        async with Rig(timeouts={"write_timeout": 5, "answer_timeout": 5}, **faults) as r:
            in_flight = await reach(r, step)
            queued = [asyncio.create_task(r.c.set_speed(s)) for s in (2.0, 3.0)]
            await asyncio.sleep(0.01)
            before = list(r.sim.writes)
            asked = time.monotonic()
            r.c.owner_stop(asked)
            r.c.owner_stop(asked + 1)  # again: still one Stop sequence
            results = await asyncio.gather(in_flight, *queued, return_exceptions=True)
            assert all(isinstance(e, RunEnded) for e in results)
            await r.c.finish()
            after = r.sim.writes[len(before):]
            assert after and set(after) == {STOP}
            stops = [e for e in r.entries if e["kind"] == "command" and e["data"] == STOP]
            assert 0 <= stops[0]["since_stop_ms"] < 500
            assert r.c.stopped_by_owner
            if not (key == CONTROL and fault == "hangs"):  # there control was never granted
                assert r.c.stop_result.confirmed

    asyncio.run(main())


@scenario()
async def test_stop_wins_when_asked_in_the_same_instant_as_a_command(r):
    await r.c.take_control()
    task = asyncio.create_task(r.c.start())
    for _ in range(2):  # queued, its write not begun
        await asyncio.sleep(0)
    if START in r.sim.writes:
        pytest.fail("the write began earlier than this test assumes")
    r.c.request_stop()
    with pytest.raises(RunEnded):
        await task
    await r.c.finish()
    assert r.sim.writes == [CONTROL, STOP]


@scenario(hangs={START: 1}, timeouts={"write_timeout": 5})
async def test_stop_waits_for_the_cancelled_write_to_unwind(r):
    """bleak on macOS keeps one write future per characteristic."""
    order, real = [], r.sim.write

    async def write(data):
        order.append(("begin", data))
        try:
            await real(data)
        finally:
            await asyncio.sleep(0.01)  # cleaning up takes more than one turn of the loop
            order.append(("end", data))

    r.sim.write = write
    await reach(r, 1)
    r.c.request_stop()
    await r.c.finish()
    assert order.index(("end", START)) < order.index(("begin", STOP))


@scenario(timeouts={"write_timeout": 5, "unwind_timeout": 0.2})
async def test_a_write_that_will_not_unwind_delays_stop_only_briefly(r):
    real = r.sim.write

    async def stubborn(data):
        if data != START:
            return await real(data)
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            try:
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                pass

    await r.c.take_control()
    r.sim.write = stubborn
    task = asyncio.create_task(r.c.start())
    await r.until(lambda: r.c.start_attempted)
    r.c.request_stop()
    await asyncio.gather(task, return_exceptions=True)
    await r.until(lambda: STOP in r.sim.writes)
    # Under the 500 ms limit, and too short for a second 200 ms wait.
    assert next(e["since_stop_ms"] for e in r.entries if e.get("since_stop_ms") is not None) < 350


@scenario()
async def test_raw_stop_command_overtakes_too(r):
    await steps(r)
    await r.c.send(STOP)
    assert r.sim.writes[-1] == STOP and r.c.stop_result.confirmed


@scenario()
async def test_broken_output_does_not_stop_stop(r):
    def broken(*a, **k):
        raise OSError("broken")

    r.c._say_to = r.c._record_to = broken
    await steps(r)
    r.c.request_stop()
    await r.c.finish()
    assert r.c.stop_result.confirmed


@pytest.mark.parametrize(
    "faults, stops, detail",
    [
        ({"refuse": {STOP: 4}}, 3, "refused"),
        ({"silent": {STOP}}, 3, "not answered"),
        ({"write_errors": {STOP: 9}}, 3, "could not be written"),
        ({"hangs": {STOP: 9}}, 3, "could not be written"),
        ({"ignores_stop": True}, 1, "no report of speed 0"),
        ({"goes_quiet_on_stop": True}, 1, "no report of speed 0"),
    ],
)
def test_unconfirmed_stop(faults, stops, detail):
    async def main():
        async with Rig(**faults) as r:
            await steps(r)
            await r.until(lambda: r.sim.speed > 0)
            r.c.request_stop()
            await r.c.finish()
            assert r.sim.writes.count(STOP) == stops
            assert not r.c.stop_result.confirmed and detail in r.c.stop_result.detail

    asyncio.run(main())


@scenario(write_errors={STOP: 1}, hangs={STOP: 1})
async def test_stop_is_retried(r):
    await steps(r)
    r.c.request_stop()
    await r.c.finish()
    assert r.sim.writes.count(STOP) == 3 and r.c.stop_result.confirmed


@scenario(delays={PAUSE: 0.3}, silent={STOP}, timeouts={"stop_try_timeout": 0.6})
async def test_late_pause_answer_is_not_stops_answer(r):
    await steps(r)
    with pytest.raises(CommandFailed, match="pause"):
        await r.c.pause()  # gives up after 0.1 s; the answer comes during Stop's first try
    await r.until(lambda: any(e["kind"] == "answer" and e["data"] == b"\x80\x08\x01" for e in r.entries))
    assert r.sim.writes.count(STOP) == 1
    r.sim.silent.clear()
    await r.c.finish()
    assert r.sim.writes.count(STOP) == 2 and r.c.stop_result.confirmed
    assert any("pause" in s and "late" in s for s in r.said)


@scenario(silent={STOP}, timeouts={"write_timeout": 5, "stop_try_timeout": 0.6})
async def test_answer_to_a_cancelled_pause_is_not_stops_answer(r):
    real = r.sim.write

    async def pause_never_returns(data):
        if data != PAUSE:
            return await real(data)
        asyncio.get_running_loop().call_later(0.1, r.sim.send, "2ad9", b"\x80\x08\x01")
        await asyncio.Event().wait()

    r.sim.write = pause_never_returns
    await steps(r)
    pausing = asyncio.create_task(r.c.pause())
    await r.until(lambda: PAUSE in r.commands())
    r.c.request_stop()
    with pytest.raises(RunEnded):
        await pausing
    await r.until(lambda: any(e["kind"] == "answer" and e["data"] == b"\x80\x08\x01" for e in r.entries))
    assert r.sim.writes.count(STOP) == 1
    r.sim.silent.clear()
    await r.c.finish()
    assert r.sim.writes.count(STOP) == 2 and r.c.stop_result.confirmed


@pytest.mark.parametrize("step", [0, 1, 2, 3])
@pytest.mark.parametrize("how", ["drop", "ff"])
def test_losing_the_treadmill_ends_the_run_and_attempts_stop(how, step):
    async def main():
        async with Rig(silent={CONTROL, START, SPEED, PAUSE} if step == 0 else (),
                       timeouts={"write_timeout": 5, "answer_timeout": 5}) as r:
            task = await reach(r, step)
            if how == "drop":
                r.sim.drop()
            else:
                r.sim.send("2ada", b"\xff")
            with pytest.raises(RunEnded, match="dropped" if how == "drop" else "control was lost"):
                await task
            await r.c.finish()
            assert r.sim.writes[-1] == STOP
            assert r.c.stop_result.confirmed == (how == "ff")

    asyncio.run(main())


@scenario()
async def test_drop_while_waiting_for_standstill(r):
    r.sim.ignores_stop = True
    r.c._standstill_timeout = 60
    await steps(r)
    r.c.request_stop()
    await r.until(lambda: r.c._standstill is not None)
    r.sim.drop()
    async with asyncio.timeout(1):
        await r.c.finish()
    assert not r.c.stop_result.confirmed


@scenario()
async def test_stop_before_any_command_sends_nothing(r):
    r.c.owner_stop(time.monotonic())
    with pytest.raises(RunEnded):
        await r.c.take_control()
    await r.c.finish()
    assert r.sim.writes == []


@scenario()
async def test_cancelling_the_caller_does_not_cut_stop_short(r):
    await steps(r)
    finishing = asyncio.create_task(r.c.finish())
    for _ in range(3):
        await asyncio.sleep(0.001)
        finishing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await finishing
    assert r.c.stop_result.confirmed


@scenario()
async def test_odd_frames_are_reported_raw_and_harmless(r):
    r.sim.send("2ad9", b"\x80")
    r.sim.send("2ad9", b"\x80\x07\x01")
    r.sim.send("2acd", b"\x84\x05\x01")
    r.sim.send("2ada", b"\x77")
    r.sim.send("2ad3", b"")
    await steps(r)
    for raw in ("not understood: 80", "80 07 01", "84 05 01", "77", "(empty)"):
        assert any(raw in s for s in r.said), raw


@scenario(goes_quiet_on_stop=True, tick=60, delays={STOP: 0.05})
async def test_speed_zero_from_before_stop_was_accepted_does_not_count(r):
    zero = b"\x84\x05" + bytes(13)
    await steps(r)
    r.sim.send("2acd", zero)
    r.c.request_stop()
    await r.until(lambda: STOP in r.sim.writes)
    r.sim.send("2acd", zero)
    assert not any(e["data"] == b"\x80\x08\x01" for e in r.entries)  # not accepted yet
    await r.c.finish()
    assert not r.c.stop_result.confirmed and "no report of speed 0" in r.c.stop_result.detail


@scenario()
async def test_waiting_for_standstill_is_announced(r):
    await steps(r)
    r.c.request_stop()
    await r.c.finish()
    accepted = next(i for i, s in enumerate(r.said) if s.startswith("<- stop: accepted"))
    assert any("report speed 0" in s and "pull the power plug" in s for s in r.said[accepted:])


@scenario()
async def test_recorded_delay_counts_from_the_owners_action(r):
    await steps(r)
    r.c.owner_stop(time.monotonic() - 0.2)
    await r.c.finish()
    assert next(e["since_stop_ms"] for e in r.entries if "since_stop_ms" in e) >= 200


@scenario()
async def test_state_reports_before_they_matter_are_harmless(r):
    for raw in (b"\xff", b"\x03", b"\x02\x01"):
        r.sim.send("2ada", raw)
    await r.c.take_control()
    for raw in (b"\x03", b"\x02\x01"):  # still before start
        r.sim.send("2ada", raw)
    await r.c.start()
    await r.c.set_speed(1.0)
    assert STOP not in r.sim.writes
