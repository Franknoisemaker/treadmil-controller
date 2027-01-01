"""Keys and screen; the whole command through a pseudo-terminal, in a process of its own."""

import json
import os
import pty
import select
import signal
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

import pytest

from treadmill import cli, terminal
from treadmill.recording import speed_changes
from treadmill.run import Readings
from treadmill.terminal import KeyParser, Keyboard, Screen, Status, status_line

STOP = "02 53 03 50 03"
START = "02 53 01 00 00 00 00 00 00 00 00 52 03"


# --- keys ---


@pytest.mark.parametrize(
    "data, keys",
    [(b"s", "s"), (b"SuUdDyYrR", "sudyr"), (b"x1\r\n\t\x00\x7f", ""), (b" ", " "),
     (b"\x1b[A\x1b[B\x1bOS\x1b[1;2S", ""), (b"\x1b[115;5u", ""), (b"\x1bs\x1bu\x1bd\x1by", ""),
     (b"\x1b[As", "s"), (b"\x1b]0;study\x07u", "u"), (b"\x1bPsuds\x1b\\d", "d"),
     (b"\x1b[ ", " "), (b"\x1b ", " "), (b"s u", " "), (b"\xc2\xa0", " "),
     ("ßüðéöà".encode(), "")],
)
def test_keys(data, keys):
    assert KeyParser().feed(data, 1.0) == list(keys)


def test_a_sequence_in_pieces():
    p = KeyParser()
    assert p.feed(b"\x1b", 1.0) == p.feed(b"[1;", 1.01) == p.feed(b"5u", 1.3) == []
    assert p.feed(b"u", 1.31) == ["u"]
    assert p.feed(b"\x1b", 2.0) == [] and p.feed(b"y", 2.5) == ["y"]  # Esc itself, and later a key
    for begun in (b"\x1b[", b"\x1bO", b"\x1bP"):  # never finished: it must not swallow the keys for good
        p = KeyParser()
        assert p.feed(begun, 1.0) == [] and p.feed(b"y", 2.5) == ["y"]


def pressed(*times, key=b"u"):
    """How many presses count when a key arrives at these times."""
    p = KeyParser()
    return sum(len(p.feed(key, at)) for at in times)


def test_a_key_held_down_does_not_count_again():
    repeats = [1.5 + 0.03 * n for n in range(60)]
    assert pressed(1.0, *repeats) == 2  # the keyboard's first delay is as long as between two presses
    assert pressed(1.0, *[1.1 + 0.1 * n for n in range(30)]) == 1  # an ignored one counts as an arrival
    assert pressed(1.0, 1.2) == 2 and pressed(1.0, 1.1) == 1
    assert pressed(*repeats, key=b" ") == 60  # never Stop
    p = KeyParser()
    assert [p.feed(k, 1.0 + n / 100) for n, k in enumerate((b"u", b"d", b"U", b"y"))] == [["u"], ["d"], [], ["y"]]


@pytest.mark.parametrize("what", ["pipe", "thread"])
def test_a_keyboard_that_fails_halfway_restores_the_terminal(monkeypatch, what):
    def fail(*_args, **_kwargs):
        raise OSError("too many open files") if what == "pipe" else RuntimeError("can't start new thread")

    master, slave = pty.openpty()
    before = termios.tcgetattr(slave)[3]
    with monkeypatch.context() as m:
        m.setattr(*((os, "pipe") if what == "pipe" else (threading.Thread, "start")), fail)
        with Keyboard(lambda *a: None, slave) as works:
            assert not works
    assert termios.tcgetattr(slave)[3] & ~termios.PENDIN == before
    os.close(slave), os.close(master)


def test_the_keyboard_reads_on_its_own_and_leaves_the_terminal_as_it_was():
    master, slave = pty.openpty()
    before = termios.tcgetattr(slave)
    os.write(master, b"uuu\n")  # typed too early
    time.sleep(0.05)
    got, change = [], threading.Event()

    def on_key(key, at):
        got.append((key, at))
        change.set()

    def wait():
        assert change.wait(3)
        change.clear()

    with Keyboard(on_key, slave) as works:
        assert works and not termios.tcgetattr(slave)[3] & (termios.ICANON | termios.ECHO)
        pressed = time.monotonic()
        os.write(master, b"s")
        wait()
        os.write(master, b"\x13 ")  # Ctrl-S does not pause anything
        wait()
        os.write(master, b"d")  # not read any more, and not left for the shell
    assert [k for k, _ in got][:2] == ["s", " "] and 0 <= got[0][1] - pressed < 0.3
    after = termios.tcgetattr(slave)
    after[3] &= ~termios.PENDIN  # the kernel's own note, set whenever ICANON comes back
    assert after == before
    os.close(slave), os.close(master)


def test_the_end_of_input_is_told():
    master, slave = pty.openpty()
    got, done = [], threading.Event()
    with Keyboard(lambda key, at: (got.append(key), done.set()), slave):
        os.close(master)
        assert done.wait(3)
    assert got == [None]
    os.close(slave)


def test_no_terminal_no_keys():
    r, w = os.pipe()
    with Keyboard(lambda *a: None, r) as works:
        assert not works
    os.close(r), os.close(w)


# --- screen ---


def test_messages_go_above_the_status_line(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "10")
    screen = Screen()
    for item in (Status("0123456789abc"), Status("0123456789abc"), "a message", Status("")):
        screen.write(item)
    clear = Screen.CLEAR
    assert capsys.readouterr().out == f"{clear}012345678{clear}a message\n012345678{clear}"


def test_status_line():
    r = Readings("running", 1.93, 75, 12, None, False)
    assert status_line(r).startswith("Space STOP | running | set to 1.9 km/h | 1:15 | 12 m | u faster d slower s start")
    r = Readings("start countdown", None, None, None, 2.4, False)
    assert status_line(r).startswith("Space STOP | start countdown | no speed yet | 2.4 waits | ")
    assert status_line(Readings("stopping", 1.6, 1, 0, None, True)).startswith("y = the belt stands still | stopping")


def test_status_line_with_old_readings():
    r = dict(state="running", set_kmh=3.2, elapsed_s=75, distance_m=12, waiting_kmh=None, can_confirm=False)
    line = status_line(Readings(**r, lost=True))
    assert line == "NOT CONNECTED | r reconnect | Ctrl-C leave | OLD: running | set to 3.2 km/h | 1:15 | 12 m"
    assert "set to 3.2 km/h" in line[:79]  # what an 80-column window shows
    line = status_line(Readings(**r, lost=True, reconnecting=True))
    assert line.startswith("NOT CONNECTED | reconnecting ... | Ctrl-C leave | OLD: running")
    assert status_line(Readings(**r, silent=True)).startswith("Space STOP | NO DATA | OLD: running | set to 3.2")


# --- the command ---


APP = """
import contextlib, fcntl, functools, sys, termios
fcntl.ioctl(0, termios.TIOCSCTTY, 0)  # so that Ctrl-C and a closed terminal send signals
from treadmill import belt_test, cli, session, terminal
from treadmill.control import Controller
from treadmill.simulator import SimulatedTreadmill
import bleak
def refuse(*a, **k): raise AssertionError("real Bluetooth")
bleak.BleakClient.__init__ = bleak.BleakScanner.__init__ = refuse
session.keep_awake = lambda say: contextlib.nullcontext()
fast = dict(poll_interval=0.05, watch_time=0.3, plug_interval=1.0, try_timeout=0.5, let_go_after=1.5)
terminal.run = functools.partial(terminal.run, **fast)
belt_test.run = functools.partial(belt_test.run, **fast)
cli.SimulatedTreadmill = functools.partial(SimulatedTreadmill, tick=0.1)
sys.exit(cli.main(sys.argv[1:]))
"""


class App:
    """The app in a process of its own, on a pseudo-terminal."""

    def __init__(self, tmp_path, *argv):
        self.folder = tmp_path / "recordings"
        self.out = b""
        self.seen = 0  # how much of `out` the last `until` went past
        self.fd, slave = pty.openpty()
        self.process = subprocess.Popen(
            [sys.executable, "-c", APP, *argv],
            cwd=tmp_path, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
        )
        self.pid = self.process.pid
        os.close(slave)

    def read(self, seconds=0.02):
        if select.select([self.fd], [], [], seconds)[0]:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                return False
            self.out += data
            return bool(data)
        return True

    def until(self, text, timeout=15):
        """Wait for `text`, after whatever was waited for before."""
        end = time.monotonic() + timeout
        while (at := self.out.find(text.encode(), self.seen)) < 0:
            assert time.monotonic() < end and self.read(), f"{text!r} not in:\n{self.out[self.seen:].decode()}"
        self.seen = at + len(text)
        return self

    def press(self, keys):
        os.write(self.fd, keys if isinstance(keys, bytes) else keys.encode())
        return self

    def exit(self, timeout=15, reading=True):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if reading:
                self.read()
            if self.process.poll() is not None:
                while reading and select.select([self.fd], [], [], 0.05)[0] and self.read():
                    pass
                return self.process.returncode
            time.sleep(0.01)
        self.process.kill()
        raise AssertionError(f"still running:\n{self.out.decode()}")

    def entries(self):
        (path,) = self.folder.iterdir()
        return [json.loads(line) for line in path.read_text().splitlines()]

    def commands(self):
        return [e["bytes"] for e in self.entries() if e["kind"] == "command"]


def speed(steps):
    return bytes([2, 0x53, 2, steps, 0, 0x51 ^ steps, 3]).hex(" ")


def test_a_whole_run_by_keys(tmp_path):
    app = App(tmp_path, "run", "--simulate", "countdown")
    app.until("Keys: s start, u faster, d slower, Space STOP").until("Ready").press("s").until("start countdown")
    app.press("u").until("1.8 km/h waits").press(b"\x1b[A\x1bdx?")
    time.sleep(0.2)  # sooner would look like a key held down
    app.press("U")
    app.until("took over 2.0 km/h").press("u").until("took over 2.2 km/h")
    app.press("d").until("set speed 1.93").until("| set to 1.9 km/h").press(" ")
    assert app.exit() == 0
    assert app.commands() == [START, speed(12), speed(14), speed(12), STOP]
    entries = app.entries()
    assert entries[0]["command"] == "run" and entries[0]["simulated"] is True
    assert next(e for e in entries if e.get("bytes") == STOP and e["kind"] == "command")["since_stop_ms"] < 500
    assert entries[-1]["stop_confirmed_by"] == "treadmill"
    assert "The run is complete." in app.out.decode() and "fff1" not in app.out.decode()
    assert all(c.kept for c in speed_changes(entries)) and len(speed_changes(entries)) == 3
    (path,) = app.folder.glob("run-*-simulated.jsonl")
    # No status line is left behind: the last thing on the screen is where the recording is.
    assert app.out.decode().replace("\r\n", "\n").endswith(f"Recording: {Path('recordings') / path.name}\n")


@pytest.mark.parametrize("argv, start, stop", [
    (["run"], lambda app: app.until("Ready").press("s"), " "),
    (["belt-test"], lambda app: app, "\x03"),
])
def test_the_standstill_key(tmp_path, argv, start, stop):
    app = App(tmp_path, *argv, "--simulate", "stays-stopping")
    start(app).until("running")
    app.press("y").press(stop).until("Stop was accepted").press("y")
    app.until("If the belt moves, PULL THE POWER PLUG").until("press y").press("y")
    assert app.exit() == 1
    entries = app.entries()
    assert app.commands()[-1] == STOP and app.commands().count(STOP) == 1
    assert entries[-1]["stop_confirmed_by"] == "owner" and entries[-1]["exit"] == 1
    confirmed = next(i for i, e in enumerate(entries) if e["kind"] == "standstill-confirmed")
    assert not any(e["kind"] in ("command", "question") for e in entries[confirmed:])


@pytest.mark.parametrize("how", ["ctrl-c", "hangup", "terminate", "closed"])
def test_every_way_out_stops_the_belt(tmp_path, how):
    app = App(tmp_path, "run").until("Ready").press("s").until("reports running")
    if how == "ctrl-c":
        app.press("\x03")
    elif how == "closed":
        os.close(app.fd)
    else:
        os.kill(app.pid, signal.SIGHUP if how == "hangup" else signal.SIGTERM)
    # 120 is Python's own: at its exit it cannot flush the output to a terminal that is gone.
    assert app.exit(reading=how != "closed") == (120 if how == "closed" else 0)
    assert app.commands() == [START, STOP]
    stop = [e for e in app.entries() if e["kind"] == "command"][1]
    assert stop["since_stop_ms"] < 500 and app.entries()[-1]["stop_confirmed"] is True


def test_a_drop_a_failed_and_a_working_reconnect_by_keys(tmp_path):
    app = App(tmp_path, "run", "--simulate", "link-drops").until("Ready").press("s").until("reports running")
    app.press("u").until("took over 1.8 km/h")
    app.until("PULL THE POWER PLUG").until("CONNECTION LOST").until("NOT CONNECTED | r reconnect | Ctrl-C leave | OLD: ")
    app.press("u").until("it is not remembered").press(" ").until("Stop cannot be sent")
    app.press("r").until("Could not reconnect").until("no other app").until("NOT CONNECTED | r reconnect")
    time.sleep(0.2)
    app.press("r").until("Connected again").until("The belt is moving. The treadmill is set to 1.8 km/h")
    app.until("Space STOP | running")
    app.press("u").until("took over 2.0 km/h").press(" ")
    assert app.exit() == 0
    assert app.commands() == [START, speed(11), speed(12), STOP]
    entries = app.entries()
    kinds = [(e["kind"], e.get("connected")) for e in entries if e["kind"] in ("disconnect", "reconnect", "reconnect-result")]
    assert kinds == [("disconnect", None), ("reconnect", None), ("reconnect-result", False), ("reconnect", None),
                     ("reconnect-result", True)]
    assert entries[0]["simulate"] == "link-drops" and entries[-1]["stop_confirmed"] is True


@pytest.mark.parametrize("how", ["ctrl-c", "hangup", "terminate", "closed"])
def test_every_way_out_works_without_a_connection(tmp_path, how):
    app = App(tmp_path, "run", "--simulate", "link-drops").until("Ready").press("s").until("NOT CONNECTED")
    if how == "ctrl-c":
        app.press("\x03")
    elif how == "closed":
        os.close(app.fd)
    else:
        os.kill(app.pid, signal.SIGHUP if how == "hangup" else signal.SIGTERM)
    assert app.exit(reading=how != "closed") == (120 if how == "closed" else 1)
    assert app.commands() == [START]
    end = app.entries()[-1]
    assert end["exit"] == 1 and end["stop"] == "not sent" and "you left" in end["outcome"]
    assert how == "closed" or "PULL THE POWER PLUG NOW" in app.out.decode()


@pytest.mark.parametrize("argv, start", [
    (["run"], lambda app: app.until("Ready").press("s").until("reports running")),
    (["belt-test"], lambda app: app.until("Holding for")),
])
def test_a_closed_terminal_does_not_keep_the_app_running(tmp_path, argv, start):
    app = App(tmp_path, *argv, "--simulate", "stays-stopping")
    start(app)
    os.close(app.fd)
    assert app.exit(reading=False) == 120
    entries = app.entries()
    assert app.commands().count(STOP) == 1
    at = next(i for i, e in enumerate(entries) if e["kind"] == "let-go")
    assert not any(e["kind"] in ("command", "question") for e in entries[at:])
    end = entries[-1]
    assert end["kind"] == "end" and end["stop_confirmed"] is False and end["stop_confirmed_by"] is None
    assert "not confirmed" in end["stop"]


def test_stop_key_during_the_countdown(tmp_path):
    app = App(tmp_path, "run", "--simulate", "countdown").until("Ready").press("s").until("start countdown").press("u")
    app.until("1.8 km/h waits")
    app.press(" ")
    assert app.exit() == 0 and app.commands() == [START, STOP]
    assert next(e for e in app.entries() if e.get("bytes") == STOP and e["kind"] == "command")["since_stop_ms"] < 500
    assert "never sent" in app.out.decode()


# --- the command line ---


@pytest.fixture
def seen(monkeypatch, tmp_path):
    calls = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_at_a_terminal", lambda: True)
    monkeypatch.setattr(terminal, "run", lambda link, **k: calls.append((link, k)) or 0)
    return calls


def test_a_run_is_simulated_like_the_real_one_by_default(seen):
    assert cli.main(["run"]) == 0
    link, options = seen[0]
    assert link.simulated and link.as_real and link.countdown == 3 and link.reports_set_speed
    assert options == {"cap": 10.0, "recordings": Path("recordings"), "simulate": None}


@pytest.mark.parametrize("name", [n for n in cli.SIMULATED if n])
def test_every_simulation_works_with_run(seen, name):
    assert cli.main(["run", "--simulate", name]) == 0
    link, options = seen[0]
    assert link.as_real and options["simulate"] == name
    assert link.reports_set_speed == (name != "too-fast")


def test_a_run_uses_the_configured_cap(seen, tmp_path):
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 5\n")
    (tmp_path / "other.toml").write_text("[speed]\nmax_kmh = 5\n")
    assert cli.main(["run"]) == 0
    (tmp_path / "config.toml").unlink()
    assert cli.main(["run", "--config", str(tmp_path / "other.toml")]) == 0
    assert [options["cap"] for _, options in seen] == [5.0, 5.0]


def test_a_cap_that_is_too_high_allows_no_run(seen, tmp_path, capsys):
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 10.1\n")
    assert cli.main(["run"]) == 1
    assert "Nothing was sent" in capsys.readouterr().out and not seen


def test_a_run_needs_a_terminal(seen, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_at_a_terminal", lambda: False)
    assert cli.main(["run"]) == cli.main(["run", "--real"]) == 1
    assert "needs an interactive terminal" in capsys.readouterr().out and not seen


@pytest.mark.parametrize("argv", [["--name", "x"], ["--index", "0"], ["--real", "--simulate", "countdown"]])
def test_conflicting_options(seen, capsys, argv):
    assert cli.main(["run", *argv]) == 1
    assert "Nothing was sent" in capsys.readouterr().out and not seen


@pytest.mark.parametrize("answer, goes_on", [("the belt may move", True), ("yes", False), ("", False)])
def test_a_real_run_needs_the_typed_confirmation(seen, monkeypatch, capsys, answer, goes_on):
    from treadmill.devices import Device

    async def fake_scan(timeout, prefixes=None):
        return [Device("LJJ-071B9F", "ADDR-1")]

    links = []
    monkeypatch.setattr(cli, "scan", fake_scan)
    monkeypatch.setattr(cli, "BleakLink", lambda address: links.append(address) or address)
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    assert cli.main(["run", "--real", "--name", "LJJ-071B9F"]) == (0 if goes_on else 1)
    out = capsys.readouterr().out
    assert "THIS WILL MOVE THE REAL BELT" in out and "Space or Ctrl-C asks for Stop" in out
    assert "its Stop worked" in out and "up to the cap of 10 km/h" in out and "tries only when you press r" in out and "does not start the belt before" in out and "pause" not in out
    assert bool(links) == bool(seen) == goes_on


def test_there_is_no_pause(capsys):
    for argv in (["--help"], ["run", "--help"], ["belt-test", "--help"]):
        with pytest.raises(SystemExit):
            cli.main(argv)
    out = capsys.readouterr().out
    assert "pause" not in out and "resume" not in out
