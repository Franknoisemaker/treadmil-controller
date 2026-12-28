import json
import threading

import pytest

from treadmill.recording import BackgroundWriter, Recorder, RecordingError, load_recording, replay


def test_round_trip_and_replay(tmp_path):
    r = Recorder(tmp_path / "new" / "folder", simulated=True, speed_kmh=1.0)
    r.write("command", "2ad9", b"\x08\x01", since_stop_ms=1.2)
    r.write("notification", "2acd", bytes.fromhex("84 05 64 00 07 00 00 00 00 00 00 00 00 09 00"))
    r.write("notification", "2ad3", b"\x00\x0d")
    assert r.close() is None
    entries = load_recording(r.path)
    assert entries[0]["kind"] == "run" and entries[0]["simulated"] is True
    assert entries[1]["channel"] == "2ad9" and entries[1]["bytes"] == "08 01" and entries[1]["since_stop_ms"] == 1.2
    assert all(e["t"] for e in entries)
    assert replay(entries).readings() == {"speed_kmh": 1.0, "distance_m": 7, "elapsed_s": 9, "state": "running"}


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
