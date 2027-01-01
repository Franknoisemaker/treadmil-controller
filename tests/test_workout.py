"""The CSV of a workout: what its rows say, the distance, and a disk that fails or hangs."""

import csv
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from test_panel import Driven, speed
from treadmill import recording, workout
from treadmill.config import WorkoutSettings
from treadmill.control import Controller
from treadmill.fitshow import START, STOP
from treadmill.recording import BackgroundFile, load_recording
from treadmill.simulator import SimulatedTreadmill
from treadmill.workout import COLUMNS, Workout, WorkoutLog

CAPTURES = sorted((Path(__file__).parent.parent / "docs/hardware/captures").glob("belt-test-*-real.jsonl"))


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        header, *rows = csv.reader(f)
    assert tuple(header) == COLUMNS
    assert all(len(row) == len(header) for row in rows)
    assert not [cell for row in rows for cell in row if cell.startswith(("=", "+", "-", "@"))]
    rows = [dict(zip(header, row)) for row in rows]
    assert {row["treadmill"] for row in rows} == {path.stem.split("-")[5]}
    return rows


def the_csv(folder):
    (path,) = folder.glob("*.csv")
    return read_csv(path)


def of(rows, event, **cells):
    return [r for r in rows if r["event"] == event and all(r[k] == v for k, v in cells.items())]


def results(rows, command="speed"):
    return [(r["command_speed_kmh"], r["result"], r["result_after_s"]) for r in of(rows, "result", command=command)]


def frame(kmh, elapsed, distance=0):
    raw = round(kmh / 1.609344 * 100)
    return b"\x84\x05" + raw.to_bytes(2, "little") + distance.to_bytes(3, "little") + bytes(6) + elapsed.to_bytes(2, "little")


class Fed:
    """A calculator, and a clock that the test moves."""

    def __init__(self, running=True, **settings):
        self.w, self.at, self.rows = Workout(WorkoutSettings(**settings), True), 1_800_000_000.0, []
        self.elapsed = 0
        if running:
            self.command(START)
            self.state("running")
            self.reading(1.609344)

    def record(self, *args, after=0.0, **extra):
        self.at += after
        self.rows += self.w.record(self.at, *args, **extra)

    def command(self, data, after=0.0, **extra):
        self.record("command", "fff2", data, after=after, **extra)

    def state(self, state, after=0.0):
        self.record("state", state=state, after=after)

    def reading(self, kmh, seconds=0, distance=0, after=None):
        self.elapsed += seconds
        self.record("notification", "2acd", frame(kmh, self.elapsed, distance), after=seconds if after is None else after)

    def begin_run(self):
        self.rows += self.w.begin_run(self.at)


# --- results ---


def test_a_speed_that_is_reported_in_time():
    f = Fed()
    f.command(speed(2.4))
    f.reading(1.609344, 1)
    f.reading(2.414, 1)
    assert results(f.rows) == [("2.41", "yes", "2.000")]


@pytest.mark.parametrize("after, result", [(5.0, "yes"), (5.01, "no")])
def test_five_seconds_are_the_limit(after, result):
    f = Fed()
    f.command(speed(2.4))
    f.reading(2.414, 1, after=after)
    assert [r[1] for r in results(f.rows)] == [result]


def test_a_speed_that_is_off_by_one_step_was_not_taken():
    f = Fed()
    f.command(speed(2.4))
    for _ in range(6):
        f.reading(2.253, 1)
    assert results(f.rows) == [("2.41", "no", "")]


@pytest.mark.parametrize("end", ["speed", "stop", "disconnect", "end", "run", "workout"])
def test_a_speed_that_was_cut_short_does_not_count(end):
    f = Fed()
    f.command(speed(2.4))
    f.at += 1
    if end in ("speed", "stop"):
        f.command(speed(2.0) if end == "speed" else STOP)
    elif end == "run":
        f.begin_run()
    elif end == "workout":
        f.rows += f.w.end(f.at)
    else:
        f.record(end)
    assert results(f.rows) == [("2.41", "interrupted", "")]
    assert f.w.speeds == {"yes": 0, "no": 0, "interrupted": 1}
    assert "none to judge, and 1 cut short" in f.w.summary(f.at)[0]


def test_what_ends_a_speed_after_its_five_seconds_does_not_excuse_it():
    f = Fed()
    f.command(speed(2.4))
    f.record("disconnect", after=6)
    assert [r[1] for r in results(f.rows)] == ["no"]


def test_a_retry_does_not_interrupt_and_each_is_judged_on_its_own():
    f = Fed()
    f.command(speed(2.4))
    f.command(speed(2.4), after=3)
    f.reading(2.414, 1, after=2.5)
    assert results(f.rows) == [("2.41", "no", ""), ("2.41", "yes", "2.500")]


def test_start_and_stop_are_accepted_when_the_state_says_so():
    f = Fed(running=False)
    f.command(START)
    f.state("start countdown, 3 s left", after=0.2)
    f.state("running", after=3)
    f.command(STOP, since_stop_ms=12.3)
    f.command(STOP, repeat=True, after=0.5)
    f.state("stopping", after=0.1)
    f.record("end", outcome="completed", stop_confirmed=True)
    assert results(f.rows, "start") == [("", "accepted", "0.200")]
    assert results(f.rows, "stop") == [("", "accepted", "0.600"), ("", "accepted", "0.100")]
    assert [(r["stop_delay_ms"], r["detail"]) for r in of(f.rows, "command", command="stop")] == [
        ("12.3", ""), ("", "repeat=True")]
    assert f.w.stop_delays == [12.3]


def test_a_stop_at_rest_is_accepted_by_the_end_of_the_run():
    f = Fed()
    f.state("idle")
    f.command(STOP, since_stop_ms=1)
    f.record("end", stop_confirmed=True)
    assert results(f.rows, "stop") == [("", "accepted", "")]
    f.begin_run()
    f.command(STOP, since_stop_ms=1)
    f.record("end", stop_confirmed=False)
    assert results(f.rows, "stop")[1:] == [("", "interrupted", "")]


def test_a_failed_write_has_its_own_row():
    f = Fed()
    f.command(speed(2.4))
    f.record("write-failed", "fff2", speed(2.4), error="it broke")
    (row,) = of(f.rows, "write-failed")
    assert row["command"] == "speed" and row["command_speed_kmh"] == "2.41" and "error=it broke" in row["detail"]


# --- running time and distance ---


@pytest.mark.parametrize("factor", [1.0, 1.05])
def test_ten_minutes_with_changes_of_speed(factor):
    f = Fed(factor=factor)
    expected = 0
    for kmh, seconds in ((1.609344, 200), (4.828, 250), (3.2187, 150)):
        for _ in range(seconds):
            f.reading(kmh, 1)
        expected += kmh / 3.6 * seconds
    assert f.w.running_s == 600
    assert f.w.distance_m == pytest.approx(expected * factor, rel=0.01)
    last = f.rows[-1]
    assert float(last["distance_m"]) == pytest.approx(f.w.distance_m, abs=0.06)
    assert last["distance_factor"] == f"{factor:g}" and last["distance_kind"] == "estimate"
    assert last["set_speed_kmh"] == "3.22"  # never corrected


def test_the_factor_is_written_exactly():
    assert {r["distance_factor"] for r in Fed(factor=1.2345678).rows} == {"1.2345678"}
    assert {r["distance_factor"] for r in Fed().rows} == {"1"}


@pytest.mark.parametrize("state", ["start countdown, 2 s left", "stopping", "idle", "ended", "paused"])
def test_only_a_running_belt_counts(state):
    f = Fed()
    f.reading(3.2, 1)
    f.state(state)
    before = f.w.distance_m
    for n in range(5):
        f.reading(3.2, 1, distance=n)
    assert f.w.running_s == 1 and f.w.distance_m == before > 0


@pytest.mark.parametrize("seconds, after", [(1, 3.5), (4, 1)])
def test_a_gap_adds_nothing(seconds, after):
    f = Fed()
    f.reading(3.2, seconds, after=after)
    assert f.w.running_s == f.w.distance_m == 0
    f.reading(3.2, 2)  # the treadmill sometimes skips a second
    assert f.w.running_s == 2


def test_a_clock_that_begins_again_and_a_new_connection_add_nothing_of_the_old():
    f = Fed()
    f.reading(3.2, 2)
    f.elapsed = 0
    f.reading(3.2, 0, after=1)
    f.reading(3.2, 1)
    assert f.w.running_s == 3
    f.record("disconnect")
    f.reading(3.2, 1)
    assert f.w.running_s == 3 and f.rows[-1]["state"] == ""
    f.state("running")
    f.reading(3.2, 1)
    assert f.w.running_s == 4 and f.w.drops == 1


def test_without_the_treadmills_clock_ours_counts():
    f = Fed()
    bare = b"\x00\x00" + (200).to_bytes(2, "little")
    f.record("notification", "2acd", bare, after=1)
    f.record("notification", "2acd", bare, after=1.5)
    assert f.w.running_s == 2.5 and f.rows[-1]["elapsed_s"] == ""


def test_the_treadmills_own_distance():
    f = Fed(distance="treadmill", factor=1.5)
    for metres in (1, 2, 4):
        f.reading(3.2, 1, distance=metres)
    f.record("end")
    f.begin_run()
    f.command(START), f.state("running")
    for metres in (4, 0, 3):  # still the old one at first
        f.reading(3.2, 1, distance=metres)
    assert f.w.distance_m == 7
    assert f.rows[-1]["distance_m"] == "7.0" and f.rows[-1]["distance_kind"] == "treadmill"
    assert {r["distance_factor"] for r in f.rows} == {""}


def test_no_distance():
    f = Fed(distance="none")
    f.reading(3.2, 1)
    assert {(r["distance_m"], r["distance_kind"], r["distance_factor"]) for r in f.rows} == {("", "none", "")}
    assert f.w.running_s == 1 and "distance off" in f.w.summary(f.at)[-1]


@pytest.mark.parametrize("path", CAPTURES, ids=lambda p: p.stem)
def test_the_real_recordings(path):
    """They have no named states, so a controller names them again.

    In the longer test, start was sent to a belt that ran already, which a run never does. The treadmill then
    went on reporting a countdown while its clock ran. A countdown adds nothing, so its clock counts up to there.
    """
    w, at, rows = Workout(WorkoutSettings(), False), 0.0, []
    controller = Controller(SimulatedTreadmill(), record=lambda *a, **k: rows.extend(w.record(at, *a, **k)))
    clock, last, starts = 0, None, 0
    for e in load_recording(path):
        at = datetime.fromisoformat(e["t"]).timestamp()
        data = bytes.fromhex(e.get("bytes", ""))
        if e["kind"] in ("answer", "notification"):
            controller.on_data(e["channel"], data)
        elif e["kind"] != "run":
            fields = {k: v for k, v in e.items() if k not in ("kind", "t", "channel", "bytes")}
            rows += w.record(at, e["kind"], e.get("channel"), data, **fields)
        starts += data == START
        if e.get("channel") == "2acd":
            elapsed = int.from_bytes(data[13:15], "little")
            if starts == 1 and last is not None:
                clock += max(0, elapsed - last)
            last = elapsed
    rows += w.end(at)
    assert w.running_s == pytest.approx(clock, abs=2)
    if clock:
        assert rows[0]["event"] == "workout-start" and rows[-1]["event"] == "workout-end"
        assert w.distance_m > 0 and w.stop_delays


# --- rows ---


def test_cells_are_safe_in_a_spreadsheet():
    f = Fed()
    for text in ("=1+1", "+1", "-1", "@x", "two\r\nlines\u2028three", "  = spaced", 'a "quoted", one', "ünï"):
        f.rows += f.w.message(f.at, text)
    f.rows += f.w.message(f.at, "-> start  (02 53)") + f.w.message(f.at, "<- start: no answer")
    texts = [r["detail"] for r in of(f.rows, "message")]
    assert texts == ["'=1+1", "'+1", "'-1", "'@x", "two  lines three", "'= spaced", 'a "quoted", one', "ünï"]
    text = workout.to_csv(f.rows)
    assert len(text.splitlines()) == len(f.rows)


def test_nothing_before_the_first_start():
    f = Fed(running=False)
    f.state("running"), f.reading(3.2, 1), f.reading(3.2, 1), f.command(STOP, since_stop_ms=1)
    f.record("disconnect"), f.record("end", outcome="x"), f.begin_run()
    assert f.rows == [] == f.w.message(f.at, "x") + f.w.end(f.at)
    assert f.w.running_s == 0 and f.w.drops == 0
    f.command(START)
    assert [(r["event"], r["run"]) for r in f.rows] == [("workout-start", "1"), ("run-start", "1"), ("command", "1")]


def test_runs_are_counted_and_the_break_belongs_to_the_one_before():
    f = Fed()
    f.record("end", outcome="completed")
    f.rows += f.w.message(f.at, "in the break")
    f.begin_run()
    f.record("end", outcome="could not connect")  # never started, and counts
    f.begin_run()
    f.rows += f.w.message(f.at, "third")
    assert [(r["detail"], r["run"]) for r in of(f.rows, "message")] == [("in the break", "1"), ("third", "3")]
    assert [r["run"] for r in of(f.rows, "run-start")] == ["1", "2", "3"]


def test_old_readings_are_not_repeated():
    f = Fed()
    f.rows += f.w.message(f.at, "x")
    assert f.rows[-1]["set_speed_kmh"] == f.rows[-1]["elapsed_s"] == "" and f.rows[-1]["state"] == "running"


# --- the log ---


def test_an_error_of_its_own_reaches_nobody_and_makes_it_incomplete(tmp_path, monkeypatch):
    log = WorkoutLog(WorkoutSettings(tmp_path), True)
    log.record("state")  # without its state; nothing has begun, so there is nothing to miss
    assert log.file is None and log.summary() == []
    log.record("command", "fff2", START)
    log.record("state")
    log.message("goes on")
    problem = log.file.problem()
    assert problem.what == "INCOMPLETE" and "KeyError" in problem.why
    log.end(), log.close(5)
    log.message("too late")
    rows = the_csv(tmp_path)
    assert of(rows, "message")[0]["detail"] == "goes on" and rows[-1]["event"] == "workout-end"


def test_two_workouts_in_one_second(tmp_path, monkeypatch):
    monkeypatch.setattr(workout.time, "time", lambda: 1_800_000_000.0)
    for _ in range(2):
        log = WorkoutLog(WorkoutSettings(tmp_path), False)
        log.record("command", "fff2", START)
        log.end(), log.close(5)
    first, second = sorted(tmp_path.iterdir(), key=lambda p: len(p.name))
    assert first.name.endswith("-real.csv") and second.name == first.name.replace(".csv", "-2.csv")
    assert first.read_bytes().startswith(b"\xef\xbb\xbftime,") and first.read_bytes() == second.read_bytes()


# --- a whole workout behind the window ---


@pytest.fixture
def driven(tmp_path):
    made = []

    def make(name=None, **options):
        made.append(Driven(tmp_path / "recordings", name, **options))
        made[-1].panel.start()
        return made[-1]

    yield make
    for d in made:
        d.leave()
        d.until(lambda: d.panel.join(0.01) or d.press("y"))


def faster(d, kmh):
    d.press("u")
    d.until(lambda: d.heard(f"took over {kmh}"))


def stop(d):
    d.press(" ")
    d.until(lambda: d.over)


def test_a_drop_is_in_the_csv(driven):
    d = driven()
    d.going()
    d.drop()
    d.press("r")
    d.until(lambda: d.heard("The belt is moving"))
    stop(d)
    d.leave()
    d.code()
    rows = the_csv(d.csvs)
    assert len(of(rows, "disconnect")) == 1 and "connection lost 1 time." in rows[-1]["detail"]
    assert of(rows, "reconnect") and of(rows, "taken-over") and of(rows, "reconnect-result")


GAP = "the distance and the running time have a gap"


@pytest.mark.parametrize("state", ["running", "start countdown, 2 s left", "stopping", "paused"])
def test_a_drop_that_may_hide_movement_is_a_gap(state):
    f = Fed()
    f.state(state)
    f.record("disconnect", after=1)
    assert f.rows[-1]["detail"].startswith(GAP)  # there even if the app is killed now
    f.record("reconnect", attempt=1, after=60)
    f.record("reconnect-result", attempt=1, connected=False, reason="x", after=1)
    f.record("reconnect", attempt=2, after=1)
    f.record("reconnect-result", attempt=2, connected=True, after=1)
    f.at += 100
    assert f.w.gaps == 1 and "gap: the connection was lost once" in f.w.summary(f.at)[-1]
    assert "for 1:03 in all" in f.w.summary(f.at)[-1]
    f.record("disconnect")  # before its state is known
    f.at += 10
    assert "lost 2 times" in f.w.summary(f.at)[-1] and "for 1:13 in all" in f.w.summary(f.at)[-1]
    f.record("end", outcome="left")
    f.at += 50
    f.rows += f.w.end(f.at)
    assert "for 1:13 in all" in f.rows[-1]["detail"] and f.rows[-1]["event"] == "workout-end"


def test_gaps_add_up_over_the_runs_of_a_workout():
    f = Fed()
    for seconds in (20, 45):
        f.command(START), f.state("running")
        f.record("disconnect")
        f.record("end", outcome="left", after=seconds)
        f.at += 100  # the break is no gap
        f.begin_run()
    assert "lost 2 times" in f.w.summary(f.at)[-1] and "for 1:05 in all" in f.w.summary(f.at)[-1]


@pytest.mark.parametrize("state", ["idle", "ended"])
def test_a_drop_at_rest_is_no_gap(state):
    f = Fed()
    f.state(state)
    f.record("disconnect")
    f.rows += f.w.end(f.at + 9)
    assert f.w.drops == 1 and not any("gap" in r["detail"] for r in f.rows)


def test_a_start_that_was_not_answered_yet_may_have_moved_the_belt():
    f = Fed()
    f.state("idle")
    f.command(START)
    f.record("disconnect")
    assert f.w.gaps == 1


def test_without_a_distance_it_has_no_gap():
    f = Fed(distance="none")
    f.record("disconnect")
    f.rows += f.w.end(f.at + 9)
    assert f.w.drops == 1 and not any("gap" in r["detail"] for r in f.rows)


def test_leaving_while_lost_is_told_from_a_normal_end(driven):
    d = driven()
    d.going()
    d.drop()
    d.leave()
    d.code()
    rows = the_csv(d.csvs)
    (drop,), (end,) = of(rows, "disconnect"), of(rows, "run-end")
    assert GAP in drop["detail"] and "you left while the treadmill was not connected" in end["detail"]
    assert "gap: the connection was lost once" in rows[-1]["detail"]
    assert any("have a gap" in text for text in d.panel.farewell())


def test_an_ignored_speed_counts_against_the_share(driven, monkeypatch):
    monkeypatch.setattr(workout, "REPORTED_WITHIN", 0.2)
    d = driven("ignores-speed")
    d.going()
    d.press("u")
    d.until(lambda: d.heard("WARNING: 1.8"))
    stop(d)
    d.leave()
    d.code()
    rows = the_csv(d.csvs)
    sent = of(rows, "command", command="speed")
    assert len(sent) == 3 and [r[1] for r in results(rows)][:2] == ["no", "no"]


def test_ten_simulated_minutes(driven):
    d = driven(tick=0.005)
    ran = lambda seconds: d.until(lambda: (d.panel.view().run.readings.elapsed_s or 0) >= seconds, timeout=30)
    d.going()
    ran(150)
    for kmh in (1.8, 2.0, 2.2, 2.4, 2.6, 2.8, 3.0):
        d.press("u")
    d.until(lambda: d.heard(f"took over {kmh}"))
    ran(400)
    for kmh in (2.8, 2.6, 2.4, 2.2):
        d.press("d")
    d.until(lambda: d.heard(f"took over {kmh}"))
    ran(600)
    stop(d)
    d.leave()
    assert d.code() == 0
    seconds = metres = last = 0
    speeds = set()
    for e in d.last:  # the recording, not the CSV
        if e["kind"] == "notification" and e["channel"] == "2acd":
            data = bytes.fromhex(e["bytes"])
            kmh, elapsed = int.from_bytes(data[2:4], "little") / 100 * 1.609344, int.from_bytes(data[13:15], "little")
            if elapsed > last:
                seconds += elapsed - last
                metres += (elapsed - last) * kmh / 3.6
                speeds.add(round(kmh, 1))
            last = elapsed
    assert seconds >= 600 and {1.6, 3.1, 2.3} <= speeds
    row = the_csv(d.csvs)[-1]
    assert row["event"] == "workout-end"
    assert float(row["distance_m"]) == pytest.approx(metres, rel=0.01)
    assert float(row["running_s"]) == pytest.approx(seconds, rel=0.01)


def test_no_start_no_csv_and_no_word_about_it(driven):
    d = driven()
    d.ready()
    assert d.panel.view().csv == d.panel.view().log_problem == ""
    d.leave()
    assert d.code() == 0 and not d.csvs.exists() and not d.heard("CSV")


def test_the_factor_changes_only_the_distance(driven, tmp_path):
    sent, distances = [], []
    for factor in (1.0, 2.0):
        d = Driven(tmp_path / f"{factor}" / "recordings", settings=WorkoutSettings(factor=factor))
        d.panel.start()
        d.going()
        faster(d, 1.8)
        stop(d)
        v = d.panel.view()
        d.leave()
        assert d.code() == 0
        last = the_csv(d.csvs)[-1]
        assert float(last["distance_m"]) == pytest.approx(v.distance_m, abs=0.06)
        sent.append(d.sim.commands), distances.append(v.distance_m / v.running_s)
        assert {r["set_speed_kmh"] for r in the_csv(d.csvs)} <= {"", "0.00", "1.61", "1.77"}
    assert sent[0] == sent[1] and 1.7 < distances[1] / distances[0] < 2.3


# --- a bad disk ---


class Disk:
    """What `_open_new` opens, for the CSV and the recordings alike; healthy until told otherwise."""

    def __init__(self, monkeypatch):
        self.error, self.works = None, threading.Event()
        self.works.set()
        real = recording._open_new

        def open_new(*args, **how):
            self.works.wait(30)
            path, file = real(*args, **how)
            return path, Opened(self, file)

        monkeypatch.setattr(recording, "_open_new", open_new)


class Opened:
    def __init__(self, disk, file):
        self.disk, self.file = disk, file

    def write(self, data):
        self.disk.works.wait(30)
        if self.disk.error:
            self.file.write(data[:5])
            raise self.disk.error
        return self.file.write(data[:1000])  # a part is enough for a file without a buffer

    def close(self):
        self.disk.works.wait(30)
        self.file.close()


@pytest.fixture
def disk(monkeypatch):
    disk = Disk(monkeypatch)
    yield disk
    disk.works.set()


@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize("how", ["hangs", "full"])
def test_a_bad_disk_delays_nothing(driven, disk, monkeypatch, how, when):
    delays = []
    record = WorkoutLog.record

    def measured(self, kind, *args, **fields):  # no file can be trusted to hold it
        if "since_stop_ms" in fields:
            delays.append(fields["since_stop_ms"])
        record(self, kind, *args, **fields)

    monkeypatch.setattr(WorkoutLog, "record", measured)
    monkeypatch.setattr(recording, "LATE_AFTER", 0.2)

    def breaks():
        if how == "hangs":
            disk.works.clear()
        else:
            disk.error = OSError(28, "No space left on device")

    if when == "before":
        breaks()
    d = driven()
    d.going()
    if when == "during":
        breaks()
    faster(d, 1.8), faster(d, 2.0)
    problem = "INCOMPLETE so far: the disk is too slow" if how == "hangs" else "INCOMPLETE: No space left on device"
    d.until(lambda: d.panel.view().log_problem == f"CSV {problem}\nRecording {problem}")
    stop(d)
    assert d.sim.commands == [START, speed(1.8), speed(2.0), STOP]
    assert len(delays) == 1 and delays[0] < 500
    began = time.monotonic()
    d.leave()
    assert d.code() == 1 and time.monotonic() - began < 4
    assert d.heard("The workout CSV is INCOMPLETE") and d.heard("The recording is INCOMPLETE")
    if how == "full" and when == "during":  # nothing follows the line that failed
        (path,) = d.csvs.iterdir()
        assert len(path.read_bytes().split(b"\n")[-1]) == 5


def test_a_disk_that_works_again_has_everything(driven, disk, monkeypatch):
    monkeypatch.setattr(recording, "LATE_AFTER", 0.2)
    d = driven()
    d.going()
    disk.works.clear()
    faster(d, 1.8)
    d.until(lambda: "so far" in d.panel.view().log_problem)
    disk.works.set()
    d.until(lambda: d.panel.view().log_problem == "")
    stop(d)
    d.leave()
    assert d.code() == 0
    rows = the_csv(d.csvs)
    assert rows[-1]["event"] == "workout-end" and len(results(rows)) == 1
    assert d.last[-1]["kind"] == "end"


def test_a_folder_that_cannot_be_made(driven, tmp_path):
    (tmp_path / "workouts").write_text("a file")
    d = driven()
    d.ready()
    assert d.panel.view().log_problem == ""
    d.press("s")
    d.until(lambda: d.panel.view().log_problem == "CSV MISSING: File exists")
    d.until(lambda: d.heard("it reports running"))
    assert d.heard("The workout CSV is MISSING: it cannot be created in ") and d.panel.view().csv == ""
    stop(d)
    assert d.sim.commands == [START, STOP] and d.heard("There is no workout CSV.")
    assert "MISSING" in d.panel.view().log_problem  # also in the break
    d.leave()
    assert d.code() == 1 and d.last[-1]["exit"] == 0  # the run itself was fine


@pytest.mark.parametrize("what", ["full", "missing", "late again"])
def test_the_farewell_says_why_a_file_is_bad(driven, disk, monkeypatch, tmp_path, what):
    if what == "missing":
        (tmp_path / "workouts").write_text("a file")
    monkeypatch.setattr(recording, "LATE_AFTER", 0.2)
    d = driven()
    d.going()
    if what == "full":
        disk.error = OSError(28, "No space left on device")
    elif what == "late again":
        disk.works.clear()
    d.until(lambda: d.panel.view().log_problem)  # told now, before the owner leaves
    if what == "late again":
        disk.works.set()
        d.until(lambda: not d.panel.view().log_problem)
    stop(d)
    if what == "late again":
        disk.works.clear()
    d.leave()
    assert d.code() == 1
    said = d.panel.farewell()
    reason = {
        "full": "The workout CSV is INCOMPLETE: writing ", "missing": "The workout CSV is MISSING: it cannot be created in ",
        "late again": "The workout CSV is INCOMPLETE so far: writing ",
    }[what]
    (why,) = [n for n, text in enumerate(said) if text.startswith(reason)]
    (results_at,) = [n for n, text in enumerate(said) if text.startswith("The workout. ")]
    assert why < results_at
    if what == "full":
        assert "No space left on device" in said[why]
        assert any(text.startswith("The recording is INCOMPLETE: ") for text in said[:results_at])


def test_without_another_thread_nothing_raises(tmp_path, monkeypatch):
    def none(*_args, **_kwargs):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(recording, "BackgroundWriter", none)
    f = BackgroundFile(tmp_path, "x", ".csv")
    f.put("text")
    assert f.close(1) and f.problem().what == "MISSING" and list(tmp_path.iterdir()) == []
