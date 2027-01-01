import json
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

from treadmill.control import Controller
from treadmill.recording import (
    BackgroundFile, BackgroundRecorder, BackgroundWriter, Recorder, RecordingError, load_recording, replay, speed_changes,
)
from treadmill.simulator import SimulatedTreadmill

CAPTURES = sorted((Path(__file__).parent.parent / "docs/hardware/captures").glob("belt-test-2026-12-30-*-real.jsonl"))


def test_round_trip_and_replay(tmp_path):
    r = Recorder(tmp_path / "new" / "folder", simulated=True, speed_kmh=1.6)
    r.write("command", "2ad9", b"\x08\x01", since_stop_ms=1.2)
    r.write("notification", "2acd", bytes.fromhex("84 05 64 00 07 00 00 00 00 00 00 00 00 09 00"))
    r.write("notification", "2ad3", b"\x00\x0d")
    assert r.close() is None
    entries = load_recording(r.path)
    assert entries[0]["kind"] == "run" and entries[0]["simulated"] is True
    assert entries[1]["channel"] == "2ad9" and entries[1]["bytes"] == "08 01" and entries[1]["since_stop_ms"] == 1.2
    assert all(e["t"] for e in entries)
    assert replay(entries).readings() == {"speed_kmh": 1.609344, "distance_m": 7, "elapsed_s": 9, "state": "running"}


def test_there_are_real_recordings():
    assert len(CAPTURES) == 9


@pytest.mark.parametrize("path", CAPTURES, ids=lambda p: p.stem)
def test_the_real_recordings_show_real_kmh(path):
    entries = load_recording(path)
    said, seen = [], 0
    controller = Controller(SimulatedTreadmill(), say=said.append)
    for n, e in enumerate(entries, 1):
        if e["kind"] not in ("answer", "notification"):
            continue
        del said[:]
        controller.on_data(e["channel"], bytes.fromhex(e["bytes"]))
        if e["channel"] == "2acd":
            raw = int.from_bytes(bytes.fromhex(e["bytes"])[2:4], "little")
            shown = {0: "0.0", 100: "1.6", 150: "2.4", 200: "3.2"}[raw]
            assert said[0].startswith(f"   2acd  set to {shown} km/h, ")
            assert f"{replay(entries[:n]).speed_kmh:.1f}" == shown
            seen += raw == 100
    assert seen


def test_never_overwrites(tmp_path):
    recorders = [Recorder(tmp_path, simulated=False) for _ in range(3)]
    assert len({r.path for r in recorders}) == 3
    assert all("-real" in r.path.name for r in recorders)
    for r in recorders:
        r.close()


def test_unwritable_folder(tmp_path):
    (tmp_path / "file").write_text("")
    with pytest.raises(RecordingError, match="Cannot create"):
        Recorder(tmp_path / "file", simulated=True)


def test_cut_off_last_line_is_left_out(tmp_path):
    p = tmp_path / "r.jsonl"
    p.write_text(json.dumps({"kind": "run"}) + "\n" + '{"kind": "comm')
    assert load_recording(p) == [{"kind": "run"}]


def test_damage_in_the_middle_is_an_error(tmp_path):
    p = tmp_path / "r.jsonl"
    p.write_text('{"kind": \n{"kind": "end"}\n')
    with pytest.raises(RecordingError, match="line 1"):
        load_recording(p)


def test_failed_write_is_reported_and_nothing_follows_it(tmp_path):
    r = Recorder(tmp_path, simulated=True)
    calls = []

    def failing(line):
        calls.append(line)
        raise OSError("disk full")

    r._append = failing
    r.write("command", "2ad9", b"\x00")
    r.write("command", "2ad9", b"\x07")
    assert r.close() == "disk full"
    assert len(calls) == 1


def test_put_does_not_wait_for_a_blocked_writer():
    release = threading.Event()
    w = BackgroundWriter(lambda text: release.wait(5))
    w.put("a")
    assert w.close(timeout=0.05) is False
    release.set()


# --- made in the background, for the window ---


def test_the_background_makes_the_same_recording(tmp_path):
    ours, theirs = (kind(tmp_path / "new", True, prefix=name, cap_kmh=10.0) for kind, name in (
        (BackgroundRecorder, "ours"), (Recorder, "theirs")))
    for r in (ours, theirs):
        r.write("command", "fff2", b"\x08\x01", since_stop_ms=1.2)
        r.write("state", state="running")
    assert ours.file.close(5) and theirs.close() is None and ours.file.problem() is None
    assert ours.file.path.name.replace("ours", "theirs") == theirs.path.name
    without_time = lambda path: [{k: v for k, v in e.items() if k != "t"} for e in load_recording(path)]
    assert without_time(ours.file.path) == without_time(theirs.path)
    ours.write("state", state="too late")
    assert ours.file.problem() is None and len(load_recording(ours.file.path)) == 3


def test_a_background_recording_never_raises(tmp_path):
    (tmp_path / "file").write_text("")
    r = BackgroundRecorder(tmp_path / "file", True, prefix="run")
    r.write("state", state="running")
    assert r.file.close(5) and r.file.path is None
    assert r.file.problem().what == "MISSING" and str(tmp_path / "file") in r.file.problem().why
    r = BackgroundRecorder(tmp_path, True, prefix="run")
    r.write("state", state=object())  # not for JSON
    r.write("state", state="running")
    assert r.file.close(5) and r.file.problem().what == "INCOMPLETE"
    assert [e["kind"] for e in load_recording(r.file.path)] == ["run", "state"]


def test_a_file_that_waits_says_so_until_it_is_written(tmp_path, monkeypatch):
    release = threading.Event()
    f = BackgroundFile(tmp_path, "x", ".csv")
    write = f._write
    monkeypatch.setattr(f, "_write", lambda data: (release.wait(5), write(data)))
    f.put("a\n"), f.put("b\n")
    assert f.problem() is None  # not yet
    began = time.monotonic()
    while not f.problem():
        assert time.monotonic() - began < 4
        time.sleep(0.01)
    assert time.monotonic() - began > 1.9 and f.problem().what == "INCOMPLETE so far"
    assert f.close(0.05) is False and f.problem()
    release.set()
    assert f.close(5) and f.problem() is None and f.path.read_text() == "a\nb\n"


# --- the state and the speeds, from the real recordings ---


FOLDER = CAPTURES[0].parent


def named_states(stamp):
    """When each state was first named, in seconds since start and since the first Stop: [(name, start, stop)]."""
    controller = Controller(SimulatedTreadmill())
    began = stopped = None
    names = []
    for e in load_recording(FOLDER / f"belt-test-{stamp}-real.jsonl"):
        at = datetime.fromisoformat(e["t"]).timestamp()
        if e["kind"] == "command":
            began = began or (at if e["bytes"].startswith("02 53 01") else None)
            stopped = stopped or (at if e["bytes"].startswith("02 53 03") else None)
        elif e["kind"] in ("answer", "notification"):
            controller.on_data(e["channel"], bytes.fromhex(e["bytes"]))
            name = controller.named_state.split(",")[0]
            if began and (not names or names[-1][0] != name):
                names.append((name, at - began, at - stopped if stopped else None))
    return names


@pytest.mark.parametrize("stamp", ["2026-12-30-181325", "2026-12-30-181512", "2026-12-30-181658",
                                   "2026-12-31-095414", "2026-12-31-095748"])
def test_a_single_stop_is_named_idle_within_a_second(stamp):
    names = [n for n in named_states(stamp) if n[0] != "idle" or n[2]]
    assert [n[0] for n in names] == ["start countdown", "running", "stopping", "idle"]
    assert names[0][1] < 0.3 and 2.8 < names[1][1] < 3.6
    assert names[2][2] < 0.2 and 0.8 <= names[3][2] <= 1.0


def test_the_first_real_stop_is_named_ended():
    names = named_states("2026-12-30-171031")
    assert names[-1][0] == "ended" and names[-1][2] == pytest.approx(1.2, abs=0.05)  # and stays so


COUNTDOWN, RUNNING = ("start countdown", 0.2), ("running", 3.4)


@pytest.mark.parametrize("stamp, expected", [
    # Seconds since start. The first three ended when the connection was lost.
    ("2026-12-30-170837", [COUNTDOWN, RUNNING]),
    ("2026-12-30-171332", [COUNTDOWN, RUNNING]),
    ("2026-12-30-181753", [COUNTDOWN, RUNNING]),
    # Start was sent 2.04 s into this one; the hardware record counts from its beginning.
    ("2026-12-30-171222", [COUNTDOWN, RUNNING, ("stopping", 7.8 - 2.04), ("start countdown", 9.45 - 2.04),
                           ("stopping", 10.08 - 2.04), ("running", 12.75 - 2.04), ("stopping", 13.05 - 2.04),
                           ("idle", 13.65 - 2.04), ("ended", 13.95 - 2.04)]),
    # The longer test of that time: "resume" at 62.54 s, Stop at 77.72 s, start at 1.61 s.
    ("2026-12-30-182126", [COUNTDOWN, RUNNING, ("idle", 62.63 - 1.61), ("start countdown", 62.72 - 1.61),
                           ("stopping", 77.81 - 1.61), ("idle", 79.91 - 1.61)]),
])
def test_the_other_recordings_name_each_state_when_it_was_reported(stamp, expected):
    names = [(name, at) for name, at, _ in named_states(stamp)]
    while names[0][0] in ("idle", "ended"):  # still about the time before start
        del names[0]
    assert [n for n, _ in names] == [n for n, _ in expected]
    assert [at for _, at in names] == pytest.approx([at for _, at in expected], abs=0.1)


def test_the_stop_that_was_never_confirmed_stays_stopping():
    names = [n[0] for n in named_states("2026-12-31-100108")]
    assert names[-3:] == ["start countdown", "running", "stopping"]


def test_speed_changes_of_the_real_longer_test():
    first, second, slower = speed_changes(load_recording(FOLDER / "belt-test-2026-12-30-182126-real.jsonl"))
    assert [c.steps for c in (first, second, slower)] == [20, 20, 15]
    assert first.reported_after < 5 and not first.kept
    assert all(c.reported_after < 5 and c.kept for c in (second, slower))


def test_a_speed_that_is_reported_late_or_never():
    def entry(kind, second, raw, channel="2acd"):
        return {"kind": kind, "t": f"2026-12-31T10:00:{second:02}.000-06:00", "channel": channel, "bytes": raw}

    ask, slow, fast = "02 53 02 14 00 45 03", "84 05 64 00" + " 00" * 11, "84 05 c8 00" + " 00" * 11
    late = [entry("command", 0, ask, "fff2"), entry("notification", 1, slow), entry("notification", 6, fast)]
    never = [entry("command", 10, ask, "fff2"), entry("notification", 11, slow)]
    assert [(c.reported_after, c.kept) for c in speed_changes(late + never)] == [(None, False)] * 2
