"""The window itself, without a screen; the whole command in a process of its own."""

import asyncio
import contextlib
import os
import pty
import select
import signal
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from test_panel import FAST, LIKELY, OTHER, Driven, Gated, NotSimulated, Real, commands, recordings, speed, whole_run  # noqa: E402
from test_workout import of, the_csv  # noqa: E402
from treadmill import cli, panel, terminal, window  # noqa: E402
from treadmill.config import WorkoutSettings  # noqa: E402
from treadmill.control import CANNOT_STOP, NOT_CONFIRMED, PULL_THE_PLUG  # noqa: E402
from treadmill.fitshow import QUESTIONS, START, STOP  # noqa: E402
from treadmill.devices import Device  # noqa: E402
from treadmill.panel import NOTHING_YET, TOO_LATE, View  # noqa: E402
from treadmill.run import (  # noqa: E402
    CHECK_BEFORE_RECONNECT, CONNECTED, CONNECTING, HOW_TO_GO_ON, LOST, RECONNECTING, STOP_UNCONFIRMED, Readings,
)

LEFT = Qt.MouseButton.LeftButton
SILENT = (
    "WARNING: the app no longer hears from the treadmill: no data for 5 s. The speed and state shown are old. "
    "Stop is still sent. If the belt does not stop, pull the power plug."
)


@pytest.fixture(scope="module")
def app():
    app = QApplication.instance() or QApplication(["test"])
    app.setQuitOnLastWindowClosed(False)
    return app


class Shown(Driven):
    """A window on a run under way. What it heard is what the window shows."""

    def __init__(self, app, *args, **options):
        super().__init__(*args, **options)
        self.app = app
        self.window = window.Window(self.panel)
        self.window.resize(self.window.minimumSize())
        self.window.show()

    def until(self, condition, timeout=10):
        end = time.monotonic() + timeout
        while not condition():
            assert time.monotonic() < end, self.all()
            self.pump()

    def pump(self, seconds=0.0):
        end = time.monotonic() + seconds
        while True:
            self.app.processEvents()
            time.sleep(0.002)
            if time.monotonic() >= end:
                return

    def all(self):
        return self.window.messages.toPlainText().splitlines()

    def click(self, button):
        QTest.mouseClick(button, LEFT)

    def going(self):
        self.ready()
        self.click(self.window.start)
        self.until(lambda: self.heard("it reports running"))

    def code(self):
        self.until(lambda: self.panel.done)
        return self.panel.exit_code


@pytest.fixture
def shown(app, tmp_path, monkeypatch):
    made = []

    def make(name=None, **options):
        s = Shown(app, tmp_path / "recordings", name, **options)
        made.append(s)
        printed = s.printed = []
        monkeypatch.setattr(sys, "excepthook", window.Errors(s.panel, printed.append))
        s.panel.start()
        return s

    yield make
    for s in made:
        s.leave()
        end = time.monotonic() + 10
        while not s.panel.done and time.monotonic() < end:
            s.press("y")
            time.sleep(0.02)
        s.window.shut()
        s.window.deleteLater()
        assert s.panel.done


# --- a run with the buttons and keys ---


def test_a_whole_run_with_the_buttons(shown):
    s = shown()
    s.going()
    s.click(s.window.faster)
    s.until(lambda: s.heard("took over 1.8"))
    s.click(s.window.faster)
    s.until(lambda: s.heard("took over 2.0"))
    s.click(s.window.slower)
    s.until(lambda: s.all().count("The treadmill took over 1.8 km/h: it is set to 1.8 km/h.") == 2)
    s.until(lambda: s.window.values[1].text() == "1.8 km/h")
    assert s.window.values[0].text() == "running" and s.window.values[2].text()[:2] == "0:"
    assert not s.window.new_run.isEnabled()
    s.click(s.window.stop)
    s.until(lambda: s.window.new_run.isEnabled())
    assert s.sim.commands == [START, speed(1.8), speed(2.0), speed(1.8), STOP]
    assert s.heard("The run is complete.") and s.heard("SIMULATED") and "nothing will move" in s.window.notice.text()
    assert "stop was confirmed" in s.window.heading.text()
    s.click(s.window.new_run)
    s.until(lambda: s.window.heading.text().startswith("Connected"))
    assert s.sim.commands[-1] == STOP


def test_the_letters_work_as_in_the_terminal(shown):
    s = shown()
    s.ready()
    QTest.keyClick(s.window.messages, "S")
    s.until(lambda: s.heard("it reports running"))
    QTest.keyClick(s.window, "u")
    s.until(lambda: s.heard("took over 1.8"))
    with_ctrl = Qt.KeyboardModifier.ControlModifier
    QTest.keyClick(s.window, Qt.Key.Key_U, with_ctrl), QTest.keyClick(s.window, Qt.Key.Key_U, Qt.KeyboardModifier.AltModifier)
    QTest.keyClick(s.window, Qt.Key.Key_Escape), QTest.keyClick(s.window, Qt.Key.Key_X)
    QTest.keyClick(s.window, Qt.Key.Key_Return)
    s.pump(0.2)
    QTest.keyClick(s.window, "d")
    s.until(lambda: s.heard("took over 1.6"))
    assert s.sim.commands == [START, speed(1.8), speed(1.6)]
    for key in "sud":
        assert f"({key})" in "".join(b.text() for b in s.window.findChildren(QPushButton))


def key_event(text, key, age=0.0, repeat=False, kind=QEvent.Type.KeyPress, modifiers=Qt.KeyboardModifier.NoModifier):
    event = QKeyEvent(kind, key, modifiers, text, repeat)
    event.setTimestamp(round((time.monotonic() - age) * 1000))
    return event


def test_a_held_letter_counts_as_in_the_terminal(shown, monkeypatch):
    s = shown()
    s.ready()
    pressed = []
    monkeypatch.setattr(s.panel, "press", lambda key, at: pressed.append(key))
    for n in range(20):  # 30 ms apart, and all delivered at once
        s.app.sendEvent(s.window, key_event("u", Qt.Key.Key_U, age=2 - 0.03 * n, repeat=n > 0))
    assert pressed == ["u"]
    for n in range(3):
        s.app.sendEvent(s.window, key_event(" ", Qt.Key.Key_Space, repeat=n > 0))
    assert pressed == ["u", " ", " ", " "]


@pytest.mark.parametrize("modifier", ["No", "Shift", "Alt", "Control", "Meta"])
@pytest.mark.parametrize("where", ["faster", "new_run", "messages", "stop"])
def test_space_is_stop_wherever_the_focus_is(shown, monkeypatch, where, modifier):
    s = shown()
    s.ready()
    pressed, clicked = [], []
    monkeypatch.setattr(s.panel, "press", lambda key, at: pressed.append(key))
    target = getattr(s.window, where)
    if where == "new_run":
        target.setEnabled(True)
    if where != "messages":
        target.clicked.connect(lambda: clicked.append(1))
        target.pressed.connect(lambda: clicked.append(1))
    target.setFocus()
    QTest.keyClick(target, Qt.Key.Key_Space, getattr(Qt.KeyboardModifier, f"{modifier}Modifier"))
    s.app.sendEvent(target, key_event("\xa0", Qt.Key.Key_nobreakspace))
    assert pressed == [" ", " "] and clicked == []


def test_stop_acts_as_the_mouse_goes_down_with_any_button(shown, monkeypatch):
    s = shown()
    s.ready()
    pressed = []
    monkeypatch.setattr(s.panel, "press", lambda key, at: pressed.append(key))
    for n, button in enumerate((LEFT, Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton), 1):
        QTest.mousePress(s.window.stop, button)
        assert pressed == [" "] * n
        QTest.mouseRelease(s.window.stop, button)
        assert pressed == [" "] * n
    QTest.mousePress(s.window.stop, LEFT)  # let go outside
    QTest.mouseRelease(s.window.stop, LEFT, pos=QPoint(-50, -50))
    s.window.stop.click()  # as VoiceOver does
    assert pressed == [" "] * 5
    QTest.mouseDClick(s.window.stop, LEFT)
    assert len(pressed) >= 6
    pressed.clear()
    QTest.mousePress(s.window.faster, LEFT)
    assert pressed == []
    QTest.mouseRelease(s.window.faster, LEFT)
    assert pressed == ["u"]


def test_press_times():
    now = time.monotonic()
    assert abs(window.press_time(round(now * 1000) - 3000) - (now - 3)) < 0.01
    assert abs(window.press_time(round(now * 1000) - 60_000) - (now - 60)) < 0.01  # not "now": it may be a late `y`
    for implausible in (0, round(now * 1000) + 60_000, round(now * 1000) - 700_000):
        assert abs(window.press_time(implausible) - now) < 0.1


@pytest.mark.parametrize("how", ["space", "button"])
def test_a_late_press_is_timed_from_the_press(shown, how):
    s = shown()
    s.going()
    if how == "space":
        event = key_event(" ", Qt.Key.Key_Space, age=0.8)
        target = s.window
    else:
        target = s.window.stop
        at = QPointF(10, 10)
        event = QMouseEvent(QEvent.Type.MouseButtonPress, at, target.mapToGlobal(at), LEFT, LEFT, Qt.KeyboardModifier.NoModifier)
        event.setTimestamp(round((time.monotonic() - 0.8) * 1000))
    s.app.sendEvent(target, event)
    s.until(lambda: s.over)
    stop = [e for e in s.last if e["kind"] == "command"][-1]
    assert 790 <= stop["since_stop_ms"] < 1100


@pytest.mark.parametrize("how", ["letter", "button"])
def test_a_late_start_is_known_to_be_late(shown, how):
    s = shown()
    s.ready()
    if how == "letter":
        s.app.sendEvent(s.window, key_event("s", Qt.Key.Key_S, age=1.5))
    else:
        late_click(s, s.window.start, 1.5)
    assert s.panel.messages(10)[-1] == TOO_LATE
    s.pump(0.2)
    assert s.sim.commands == []


@pytest.mark.parametrize("how", ["letter", "button"])
def test_a_confirmation_is_timed_from_the_press(shown, monkeypatch, how):
    s = shown()
    s.ready()
    pressed = []
    monkeypatch.setattr(s.panel, "press", lambda key, at: pressed.append((key, time.monotonic() - at)))
    if how == "letter":
        s.app.sendEvent(s.window, key_event("y", Qt.Key.Key_Y, age=1.5))
    else:
        late_click(s, s.window.confirm, 1.5)
    assert [key for key, _ in pressed] == ["y"] and 1.49 <= pressed[0][1] < 2


def late_click(s, button, age):
    at = QPointF(10, 10)
    for kind, held in ((QEvent.Type.MouseButtonPress, LEFT), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        event = QMouseEvent(kind, at, button.mapToGlobal(at), LEFT, held, Qt.KeyboardModifier.NoModifier)
        event.setTimestamp(round((time.monotonic() - age) * 1000))
        s.app.sendEvent(button, event)


# --- Stop with a window in the way ---


@pytest.mark.parametrize("how", ["space", "button"])
def test_stop_is_the_next_command_in_a_flood_of_messages(shown, how):
    s = shown("countdown", countdown=100)
    s.ready()
    s.click(s.window.start)
    s.until(lambda: s.sim.counting)
    s.click(s.window.faster)
    s.until(lambda: s.window.values[3].text() == "1.8 km/h")
    flooding = threading.Event()

    def flood():
        while not flooding.is_set():
            for n in range(100):
                s.panel.say(f"message {n} " + "x" * 80)
            time.sleep(0.005)

    thread = threading.Thread(target=flood)
    thread.start()
    try:
        s.pump(0.5)
        QTest.keyClick(s.window, " ") if how == "space" else s.click(s.window.stop)
        s.until(lambda: STOP in s.sim.commands)
    finally:
        flooding.set()
        thread.join()
    s.until(lambda: s.over)
    assert s.sim.commands == [START, STOP]
    assert [e for e in s.last if e["kind"] == "command"][-1]["since_stop_ms"] < 500


@pytest.mark.parametrize("busy", [False, True])
def test_a_frozen_window_holds_up_nothing(shown, busy):
    s = shown(timeouts={"too_fast_time": 1.0})
    s.going()
    began = time.time()
    s.sim.speed_factor, s.sim.reports_set_speed = 2.0, False  # the belt gets too fast by itself
    if busy:  # in Python code, which has to be interrupted for the other thread
        end = time.monotonic() + 3
        while time.monotonic() < end:
            pass
    else:
        time.sleep(3)
    thawed = time.time()
    s.until(lambda: s.over)
    at = lambda e: datetime.fromisoformat(e["t"]).timestamp()
    stop = [e for e in s.last if e["kind"] == "command"][-1]
    assert stop["bytes"] == STOP.hex(" ") and "speed is too high" in s.last[-1]["outcome"]
    assert began + 0.9 < at(stop) < began + 1.7 < thawed and stop["since_stop_ms"] < 100
    end = at(s.last[-1])
    asked = [t for e in s.last if e["kind"] == "question" and began <= (t := at(e)) <= end]
    assert max(b - a for a, b in zip([began, *asked], [*asked, end])) < 0.3


# --- the workout ---


def test_a_workout_can_be_read_from_its_csv_alone(shown):
    s = shown(settings=WorkoutSettings(factor=1.05))
    s.going()
    s.click(s.window.faster)
    s.until(lambda: s.heard("took over 1.8"))
    s.click(s.window.faster)
    s.until(lambda: s.heard("took over 2.0"))
    s.click(s.window.stop)
    s.until(lambda: s.window.new_run.isEnabled())
    (path,) = s.csvs.iterdir()
    assert s.window.log.full_text == f"Workout CSV: {path}" and s.heard(f"Workout CSV: {path}")
    assert s.heard("The workout so far. Speeds reported as set within 5 s: 2 of 2. Stop: written ")
    s.window.messages.clear()
    s.click(s.window.new_run)
    s.ready()
    s.click(s.window.start)
    s.until(lambda: s.heard("it reports running"))
    s.click(s.window.faster)
    s.until(lambda: s.heard("took over 1.8"))
    s.click(s.window.stop)
    s.until(lambda: s.window.new_run.isEnabled())
    running, distance = s.window.values[4].text(), s.window.values[5].text()
    s.window.close()
    assert s.code() == 0

    rows = the_csv(s.csvs)  # from here on only this
    assert rows[0]["event"] == "workout-start" and rows[-1]["event"] == "workout-end"
    taken = [r["result"] for r in rows if r["event"] == "result" and r["command"] == "speed"]
    stops = [float(r["stop_delay_ms"]) for r in rows if r["stop_delay_ms"]]
    begun = [datetime.fromisoformat(r["time"]) for r in rows]
    assert begun == sorted(begun) and {r["run"] for r in rows} == {"1", "2"}
    assert sum(r["event"] == "disconnect" for r in rows) == 0
    length = (begun[-1] - begun[0]).total_seconds()
    assert length == pytest.approx(float(rows[-1]["workout_s"]), abs=0.01)

    # The same as in the recordings, and in the window.
    first, second = recordings(s.folder)
    entries = first + second
    assert taken == ["yes"] * 3 == ["yes" for e in entries if e.get("bytes", "").startswith("02 53 02") and e["kind"] == "command"]
    assert stops == [e["since_stop_ms"] for e in entries if "since_stop_ms" in e] and max(stops) < 500
    recorded = [datetime.fromisoformat(e["t"]).timestamp() for e in entries if e["kind"] == "command"]
    logged = [datetime.fromisoformat(r["time"]).timestamp() for r in rows if r["event"] == "command"]
    assert logged == pytest.approx(recorded, abs=0.1) and len(logged) == 7
    assert running == window.minutes(float(rows[-1]["running_s"])) and float(rows[-1]["running_s"]) > 0
    assert distance == window.metres(float(rows[-1]["distance_m"]))
    estimate = before = 0
    for r in rows:
        if r["event"] == "reading":
            estimate += 1.05 * float(r["set_speed_kmh"]) / 3.6 * (float(r["running_s"]) - before)
            before = float(r["running_s"])
    assert float(rows[-1]["distance_m"]) == pytest.approx(estimate, rel=0.01)


def test_the_real_workout_says_real(staged):
    s = staged()
    pick(s)
    confirm(s)
    s.going()
    s.window.close()
    assert s.code() == 0
    (path,) = s.csvs.iterdir()
    assert path.stem.endswith("-real") and {r["treadmill"] for r in the_csv(s.csvs)} == {"real"}


def test_the_csv_survives_a_kill(start, tmp_path):
    a = start().going()
    time.sleep(1)
    at = time.time()
    a.process.kill()
    a.process.wait()
    rows = the_csv(tmp_path / "workouts")
    assert -0.1 < at - datetime.fromisoformat(rows[-1]["time"]).timestamp() < 2
    assert rows[-1]["event"] != "workout-end" and any(r["event"] == "reading" for r in rows)


def test_the_folder_and_factor_of_the_config(start, tmp_path):
    (tmp_path / "config.toml").write_text('[workouts]\nfolder = "a/new one"\n[distance]\nfactor = 1.05\n')
    a = start().going().send("ctrl-c")
    assert a.exit() == 0 and not (tmp_path / "workouts").exists()
    rows = the_csv(tmp_path / "a" / "new one")
    assert {r["distance_factor"] for r in rows} == {"1.05"}
    assert "Workout CSV: " in a.out.decode() and "The workout. Speeds: none to judge" in a.out.decode()


@pytest.mark.parametrize("real", [False, True])
def test_a_wrong_setting_is_refused_before_the_window(monkeypatch, tmp_path, capsys, real):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(window, "run", lambda *a, **k: pytest.fail("it opened"))
    monkeypatch.setattr(cli, "_at_a_terminal", lambda: True)
    (tmp_path / "config.toml").write_text("[distance]\nfactor = 2.1\n")
    assert cli.main(["window", *(["--real"] if real else [])]) == 1
    assert capsys.readouterr().out == (
        "config.toml: [distance] factor must be a number from 0.5 to 2.0, not 2.1. Nothing was sent.\n")


LOG_PROBLEMS = (
    "CSV MISSING: Permission denied",
    "CSV INCOMPLETE so far: the disk is too slow\nRecording INCOMPLETE: Resource temporarily unavailable… (and 12 more)",
)


@pytest.mark.parametrize("real", [False, True])
def test_a_log_problem_is_readable_at_every_stage(shown, staged, monkeypatch, real):
    s = staged() if real else shown()
    w, showing = s.window, [None]
    s.until(lambda: not s.panel.view().run.connecting) if not real else None
    monkeypatch.setattr(s.panel, "view", lambda: showing[0])
    places = set()
    for v in [*([replace(panel.NEW, choosing=True)] if real else []), *views()]:
        for problem in ("", *LOG_PROBLEMS):
            showing[0] = replace(v, log_problem=problem, csv="/somewhere/workout.csv")
            w.refresh()
            assert w.log.isVisible() and w.log.text() == (problem or "Workout CSV: /somewhere/workout.csv")
            assert w.log.font().pixelSize() >= 11
            places.add(w.log.geometry().getRect())
    assert len(places) == 1 and w.size() == w.minimumSize() and w.height() <= (800 if real else 720)
    assert not w.log.geometry().intersects(w.stop.geometry()) and w.rect().contains(w.log.geometry())
    colour = lambda: w.grab().toImage().pixelColor(w.log.geometry().topRight() + QPoint(-6, 6)).name()
    assert colour() not in ("#ffd800", "#c00000")
    with_problem = colour()
    showing[0] = replace(showing[0], log_problem="")
    w.refresh()
    assert colour() != with_problem


def test_a_log_problem_stays_in_the_window_from_run_to_run(shown, tmp_path):
    (tmp_path / "workouts").write_text("a file")
    s = shown()
    s.going()
    s.until(lambda: s.window.log.text() == "CSV MISSING: File exists")
    s.click(s.window.stop)
    s.until(lambda: s.window.new_run.isEnabled())
    assert s.window.log.text() == "CSV MISSING: File exists" and s.heard("There is no workout CSV.")
    s.click(s.window.new_run)
    s.until(lambda: s.window.heading.text().startswith("Connected"))
    assert s.window.log.text() == "CSV MISSING: File exists"
    s.window.close()
    assert s.code() == 1


# --- layout ---


WARNINGS = (
    "", PULL_THE_PLUG, CANNOT_STOP, NOT_CONFIRMED, SILENT, f"{PULL_THE_PLUG}\n{SILENT}",
    "Could not reconnect: simulated: the treadmill cannot be reached. Check that the treadmill is switched on and in "
    f"range, and that no other app (FitShow, Kinomap) is connected to it. {CANNOT_STOP} Press r to reconnect, or "
    f"Ctrl-C to leave.\n{SILENT}",
    STOP_UNCONFIRMED,
    "Could not reconnect: this device is missing what the app needs: the FitShow channels fff2 and fff1 in service fff0, "
    f"2acd. {CHECK_BEFORE_RECONNECT} {CANNOT_STOP} {panel.in_a_window(HOW_TO_GO_ON)}\n{STOP_UNCONFIRMED}",
    f"NOT CONNECTED yet, so Stop cannot be sent. {CANNOT_STOP} Press Space again once the app is connected."
    f"\n{STOP_UNCONFIRMED}",
    f"{PULL_THE_PLUG}\n{STOP_UNCONFIRMED}\n{SILENT}",
)
FOUND = ("", panel.ASKING, panel.MOVING, panel.ABOUT_TO_MOVE, panel.RESTING, panel.OTHERWISE)
STATES = ("unknown", "idle", "running", "start countdown, 5 s left", "safety key pulled, or something as long")


def views():
    """Every state the window can show."""
    for state in STATES:
        known = Readings(state, 10.0, 35999, 12, 9.8, False)
        for r in (known, Readings(state, None, None, None, None, False), replace(known, can_confirm=True),
                  replace(known, lost=True), replace(known, lost=True, reconnecting=True), replace(known, silent=True)):
            for run in (replace(NOTHING_YET, readings=r), replace(NOTHING_YET, readings=r, connecting=False),
                        replace(NOTHING_YET, readings=r, connecting=False, started=True),
                        replace(NOTHING_YET, readings=r, connecting=False, started=True, stopping=True, ended=True),
                        *(replace(NOTHING_YET, readings=r, connecting=False, started=True, found=f) for f in FOUND[1:])):
                run = replace(run, connection=(
                    RECONNECTING if r.reconnecting else LOST if r.lost else panel.SILENT if r.silent
                    else CONNECTING if run.connecting else CONNECTED))
                for over, leaving, again in ((False, False, False), (False, True, False), (True, False, True),
                                             (True, False, False), (True, True, False)):
                    yield View(run, over, again, again, leaving, "")
        closing = replace(NOTHING_YET, readings=known, connecting=False, started=True, stopping=True, ended=True)
        yield View(replace(closing, connection=LOST), False, False, False, True, "")  # dropped while closing


def test_stop_is_always_there_and_nothing_moves(shown, monkeypatch):
    s = shown()
    s.ready()
    w = s.window
    buttons = w.findChildren(QPushButton)
    assert len(buttons) == 7
    w.resize(1, 1)
    assert w.size() == w.minimumSize() and w.height() <= 720
    places, showing = set(), [None]
    monkeypatch.setattr(s.panel, "view", lambda: showing[0])
    everything = [replace(v, alert=alert) for v in views() for alert in WARNINGS[:1]]
    everything += [replace(next(views()), alert=alert) for alert in WARNINGS]
    for v in everything:
        showing[0] = v
        w.refresh()
        w.layout().activate()
        assert w.stop.isVisible() and w.stop.isEnabled() and w.rect().contains(w.stop.geometry())
        assert w.confirm.isVisible() == (v.run.readings.can_confirm and not v.over)
        assert w.connection.text() == window.CONNECTION_TEXTS[v.connection]
        assert w.connection.font().pixelSize() >= 11 and w.heading.font().pixelSize() >= 11
        assert w.new_run.isVisible() != w.reconnect.isVisible()
        assert all(c.fontMetrics().horizontalAdvance(c.text()) <= c.width() for c in w.captions)
        for text in (w.heading, w.warning, *w.values, w.notice, w.log, w.connection):
            assert text.text() == text.full_text and text.font().pixelSize() >= text.SMALLEST
        places.add(tuple((b.x(), b.y(), b.width(), b.height()) for b in [*buttons, w.messages, w.warning, *w.captions, *w.values, w.connection]))
    assert len(places) == 1
    others = [b for b in buttons if b is not w.stop]
    assert all(w.stop.width() * w.stop.height() > 3 * b.width() * b.height() for b in others)
    assert w.reconnect.geometry() == w.new_run.geometry()
    others.remove(w.reconnect), buttons.remove(w.reconnect)  # never both
    assert w.stop.styleSheet() and not any(b.styleSheet() for b in others)
    assert "STOP" in w.stop.text() and not any("stop" in b.text().lower() for b in others)
    assert not any(a.geometry().intersects(b.geometry()) for a in buttons for b in buttons if a is not b)
    # A double click on New run must not reach Start.
    assert not w.new_run.geometry().intersects(w.start.geometry())
    image = w.grab().toImage()
    assert image.pixelColor(w.stop.geometry().topLeft() + QPoint(20, 20)).name() == "#c00000"


def test_a_warning_of_any_length_keeps_its_end(shown):
    s = shown()
    s.ready()
    began = time.thread_time()  # its own work only: a busy Mac must not fail this
    s.window.warning.show_text("why " * 1000 + CANNOT_STOP)
    assert time.thread_time() - began < 0.5
    assert s.window.warning.text().endswith(CANNOT_STOP)


def test_what_is_not_known_is_called_unknown():
    assert window.reading_texts(View(NOTHING_YET, False, False, False, False, "")) == ("unknown", "unknown", "unknown", "none")
    r = Readings("running", 1.93, 75, 12, 2.4, False)
    v = View(replace(NOTHING_YET, readings=r), False, False, False, False, "")
    assert window.reading_texts(v) == ("running", "1.9 km/h", "1:15", "2.4 km/h")


@pytest.mark.parametrize("kind, caption, text", [
    ("estimate", "Distance (estimate)", "0 m"), ("treadmill", "Distance (treadmill)", "0 m"), ("none", "Distance", "off"),
])
def test_readings_are_labelled(shown, kind, caption, text):
    s = shown(settings=WorkoutSettings(distance=kind))
    s.until(lambda: s.window.values[5].text() == text)
    texts = [label.text() for label in s.window.findChildren(window.QLabel)]
    assert "Set to" in texts and "Total running time" in texts
    assert [t for t in texts if "distance" in t.lower()] == [caption]


def test_readings_arrive_within_a_second(shown):
    s = shown(timeouts={"too_fast_time": 10})
    s.going()
    began = time.monotonic()
    s.sim.target = 400  # somebody at the treadmill
    s.until(lambda: s.window.values[1].text() == "6.4 km/h")
    assert time.monotonic() - began < 1 and not s.over


def test_earlier_messages_can_be_read_in_peace(shown):
    s = shown()
    s.ready()
    for n in range(1000):
        s.panel.say(f"message {n}")
    s.until(lambda: s.heard("message 999"))
    bar = s.window.messages.verticalScrollBar()
    assert bar.value() == bar.maximum()  # follows while the end is in view
    assert [t for t in s.all() if t.startswith("message ")] == [f"message {n}" for n in range(1000)]
    bar.setValue(300)
    top = s.window.messages.firstVisibleBlock().text()
    for n in range(500):
        s.panel.say(f"later {n}")
    s.until(lambda: s.heard("later 499"))
    assert bar.value() == 300 and s.window.messages.firstVisibleBlock().text() == top


# --- the standstill, the warning ---


def test_headings():
    def text(over=False, started=True, stopping=False, leaving=False, found="", connection=CONNECTED, **readings):
        r = replace(NOTHING_YET.readings, **readings)
        run = replace(NOTHING_YET, readings=r, connecting=False, started=started, stopping=stopping, ended=stopping,
                      found=found, connection=connection)
        return window.heading(View(run, over, False, False, leaving, ""))

    assert text() == "Run in progress"
    assert text(stopping=True) == "STOPPING: waiting until the stop is confirmed"
    assert text(stopping=True, leaving=True) == "CLOSING as soon as the stop is confirmed"
    assert text(started=False, leaving=True) == "CLOSING: disconnecting"
    assert text(lost=True, leaving=True) == "CLOSING: disconnecting"
    assert text(stopping=True, leaving=True, connection=LOST) == "CLOSING: disconnecting"  # a drop while closing
    assert text(lost=True) == "CONNECTION LOST: press Reconnect (r). The readings are OLD"
    assert text(lost=True, reconnecting=True) == "CONNECTION LOST, reconnecting ... The readings are OLD"
    assert text(silent=True) == "NO DATA from the treadmill: the readings are OLD"
    # Without a connection nothing is being stopped, whatever was asked for before.
    assert text(lost=True, stopping=True) == text(lost=True)
    assert text(lost=True, reconnecting=True, stopping=True) == text(lost=True, reconnecting=True)
    assert text(silent=True, stopping=True) == text(silent=True)
    assert text(over=True) == "The run has ended. STOP WAS NOT CONFIRMED: check the belt, then close the window"

    again = "Connected again.\n"
    assert text(found=panel.ASKING) == f"{again}The app is asking the treadmill for its state"
    assert text(found=panel.MOVING, set_kmh=2.414) == f"{again}THE BELT IS MOVING, set to 2.4 km/h"
    assert text(found=panel.ABOUT_TO_MOVE, set_kmh=1.6) == f"{again}THE BELT IS ABOUT TO MOVE, set to 1.6 km/h"
    unknown = "Its set speed is not known yet"
    assert text(found=panel.MOVING) == f"{again}THE BELT IS MOVING. {unknown}"
    assert text(found=panel.ABOUT_TO_MOVE) == f"{again}THE BELT IS ABOUT TO MOVE. {unknown}"
    assert text(found=panel.RESTING) == f"{again}The treadmill is at rest"
    assert text(found=panel.OTHERWISE, state="paused") == f"{again}The treadmill reports: paused"
    # Stop and silence come first.
    assert text(found=panel.MOVING, stopping=True) == text(stopping=True)
    assert text(found=panel.MOVING, silent=True) == text(silent=True)


# --- losing the connection ---


def captions(s):
    return [c.text() for c in s.window.captions]


MARKED = ["State (OLD)", "Set to (OLD)", "Elapsed time (OLD)", "Waiting to be sent", "Total running time", "Distance (estimate)"]
PLAIN = [c.removesuffix(" (OLD)") for c in MARKED]


def colour_of(s, widget):
    return s.window.grab().toImage().pixelColor(widget.mapTo(s.window, QPoint(2, 2))).name()


def shows_a_loss(s):
    w = s.window
    return (
        w.connection.text() == "CONNECTION LOST" and captions(s) == MARKED and w.stop.isEnabled()
        and not any(b.isEnabled() for b in (w.start, w.faster, w.slower)) and w.reconnect.isVisible() and w.reconnect.isEnabled()
    )


def lose(s):
    """Drop the connection, and wait until the window shows it."""
    s.panel._loop.call_soon_threadsafe(s.sim.drop)
    s.until(lambda: shows_a_loss(s))


def test_a_loss_is_shown_within_a_second_and_handed_back(shown):
    s = shown()
    s.until(lambda: s.window.connection.text() == "CONNECTED")
    s.going()
    w = s.window
    assert captions(s) == PLAIN and not w.reconnect.isVisible() and w.new_run.isVisible()
    plain = colour_of(s, w.connection)
    began = time.monotonic()
    s.panel._loop.call_soon_threadsafe(s.sim.drop)
    s.until(lambda: shows_a_loss(s) and w.warning.text() == CANNOT_STOP)
    assert time.monotonic() - began < 1
    assert colour_of(s, w.connection) == "#c00000" != plain and "CONNECTION LOST" in w.heading.text()
    assert "#808080" in w.values[0].styleSheet() and not w.values[4].styleSheet() and not w.new_run.isVisible()

    n = len(s.sim.writes)
    QTest.keyClick(w, " "), s.click(w.stop)
    s.until(lambda: sum("so Stop cannot be sent" in t for t in s.all()) == 2)
    s.click(w.start), s.click(w.faster), s.click(w.slower)
    assert len(s.sim.writes) == n

    s.click(w.reconnect)
    s.until(lambda: "THE BELT IS MOVING, set to 1.6 km/h" in w.heading.text())
    s.pump(0.3)
    assert set(s.sim.writes[n:]) <= set(QUESTIONS) and len(s.sim.writes) > n
    assert w.connection.text() == "CONNECTED" and captions(s) == PLAIN and w.warning.text() == ""
    assert not w.values[0].styleSheet() and colour_of(s, w.connection) == plain
    assert not w.reconnect.isVisible() and w.new_run.isVisible() and not w.new_run.isEnabled()
    elapsed = s.panel.view().run.readings.elapsed_s
    s.until(lambda: s.panel.view().run.readings.elapsed_s > elapsed)

    s.click(w.faster)
    s.until(lambda: s.heard("took over 1.8") and "set to 1.8 km/h" in w.heading.text())
    s.click(w.slower)
    s.until(lambda: s.heard("took over 1.6"))
    s.click(w.stop)
    s.until(lambda: w.new_run.isEnabled())
    assert s.sim.commands == [START, speed(1.8), speed(1.6), STOP]
    assert [e for e in s.last if e["kind"] == "command"][-1]["since_stop_ms"] < 500
    assert w.connection.text() == "NOT CONNECTED"


def test_a_loss_before_start(shown):
    s = shown()
    s.ready()
    lose(s)
    assert s.window.warning.text() == ""
    s.click(s.window.reconnect)
    s.until(lambda: "at rest" in s.window.heading.text())
    s.click(s.window.start)
    s.until(lambda: s.heard("it reports running") and s.window.heading.text() == "Run in progress")
    assert s.sim.commands == [START]


def test_a_failed_attempt_leaves_the_owner_in_charge(shown):
    s = shown(link=Gated())
    s.going()
    lose(s)
    w = s.window
    s.click(w.reconnect)
    s.until(lambda: w.connection.text() == "CONNECTION LOST, RECONNECTING")
    assert w.reconnect.isVisible() and not w.reconnect.isEnabled() and w.stop.isEnabled() and captions(s) == MARKED
    assert not any(b.isEnabled() for b in (w.start, w.faster, w.slower))
    assert w.warning.text() == CANNOT_STOP
    began = time.monotonic()
    s.pump(0.1)
    assert time.monotonic() - began < 0.5  # it responds
    s.sim.refuses = 1
    s.sim.gate.set()
    s.until(lambda: shows_a_loss(s) and "cannot be reached" in w.warning.text())
    assert CANNOT_STOP in w.warning.text()
    s.pump(0.3)
    assert shows_a_loss(s) and sum(e["kind"] == "reconnect" for e in s.last) == 1
    s.click(w.reconnect)
    s.until(lambda: "THE BELT IS MOVING" in w.heading.text())


def test_closing_during_an_attempt(shown):
    s = shown(link=Gated())
    s.going()
    lose(s)
    s.click(s.window.reconnect)
    s.until(lambda: s.window.connection.text() == "CONNECTION LOST, RECONNECTING")
    began = time.monotonic()
    s.window.close()
    assert s.code() == 1 and time.monotonic() - began < 3 and s.sim.commands == [START]
    s.window.refresh()
    assert s.window.connection.text() == "CONNECTION LOST"


def attempts(s):
    return sum(e["kind"] == "reconnect" for e in s.last)


@pytest.mark.parametrize("how", ["double click", "held letter"])
def test_one_press_of_reconnect_is_one_attempt(shown, how):
    s = shown()
    s.going()
    lose(s)
    s.sim.refuses = 99
    w = s.window
    if how == "double click":
        QTest.mousePress(w.reconnect, LEFT), QTest.mouseRelease(w.reconnect, LEFT)
        s.until(lambda: s.heard("Could not reconnect") and w.reconnect.isEnabled())  # over before the second click
        at = QPointF(10, 10)
        event = QMouseEvent(QEvent.Type.MouseButtonDblClick, at, w.reconnect.mapToGlobal(at), LEFT, LEFT, Qt.KeyboardModifier.NoModifier)
        s.app.sendEvent(w.reconnect, event)
        QTest.mouseRelease(w.reconnect, LEFT)
    else:
        for n in range(10):
            s.app.sendEvent(w, key_event("r", Qt.Key.Key_R, repeat=n > 0))
            s.pump(0.2 if n < 2 else 0)
    s.pump(0.3)
    assert s.sim.refuses == 98 and attempts(s) == 1
    s.click(w.reconnect)
    s.until(lambda: s.sim.refuses == 97)


def test_reconnect_is_only_the_key(shown, monkeypatch):
    s = shown()
    s.going()
    lose(s)
    pressed = []
    monkeypatch.setattr(s.panel, "press", lambda key, at: pressed.append(key))
    s.click(s.window.reconnect)
    assert pressed == ["r"]


def test_a_press_that_the_loss_cut_short_does_not_time_a_later_click(shown, monkeypatch):
    s = shown()
    s.going()
    QTest.mousePress(s.window.faster, LEFT)
    lose(s)
    QTest.mouseRelease(s.window.faster, LEFT)
    s.click(s.window.reconnect)
    s.until(lambda: s.window.faster.isEnabled())
    pressed = []
    monkeypatch.setattr(s.panel, "press", lambda key, at: pressed.append((key, at)))
    before = time.monotonic()
    s.window.faster.click()
    assert [key for key, _ in pressed] == ["u"] and pressed[0][1] >= before


def test_a_silent_treadmill_is_shown(shown):
    s = shown(timeouts={"silent_after": 0.3, "fresh_for": 5})
    s.going()
    w = s.window
    s.sim.quiet |= {"state", "speed"}
    s.until(lambda: w.connection.text() == "CONNECTED, NO DATA")
    assert captions(s) == MARKED and "no longer hears" in w.warning.text() and "NO DATA" in w.heading.text()
    assert w.stop.isEnabled() and w.faster.isEnabled() and not w.reconnect.isVisible()
    s.sim.quiet.clear()
    s.until(lambda: w.connection.text() == "CONNECTED")
    assert captions(s) == PLAIN and w.warning.text() == ""
    s.sim.quiet |= {"state", "speed"}
    s.until(lambda: w.connection.text() == "CONNECTED, NO DATA")
    s.click(w.stop)
    s.until(lambda: STOP in s.sim.commands)
    s.sim.quiet.clear()
    s.until(lambda: s.over)


def test_an_unconfirmed_stop_is_told_after_the_reconnect(shown):
    s = shown(ignores_stop=99)
    s.going()
    s.click(s.window.stop)
    s.until(lambda: STOP in s.sim.commands)
    lose(s)
    n = len(s.sim.writes)
    s.sim.ignores_stop = 0
    s.click(s.window.reconnect)
    s.until(lambda: "THE BELT IS MOVING" in s.window.heading.text())
    s.pump(0.2)
    assert s.window.warning.text() == STOP_UNCONFIRMED and set(s.sim.writes[n:]) <= set(QUESTIONS)
    s.click(s.window.stop)
    s.until(lambda: s.window.new_run.isEnabled())
    assert s.window.warning.text() == ""


def test_the_warning_area_is_yellow_only_with_a_warning(shown):
    s = shown()
    s.ready()

    def colour():
        s.window.refresh()
        corner = s.window.warning.geometry().topRight() + QPoint(-6, 6)
        return s.window.grab().toImage().pixelColor(corner).name()

    plain = colour()
    s.panel.say(PULL_THE_PLUG)
    assert colour() == "#ffd800" != plain
    s.panel._plug = ""
    assert colour() == plain


def test_a_broken_display_still_shows_messages_and_the_confirmation(shown, monkeypatch):
    def broken(*_args):
        raise ValueError("it is broken")

    s = shown("stays-stopping")
    s.going()
    monkeypatch.setattr(window, "heading", broken)
    s.until(lambda: s.window.confirm.isVisible() and s.heard("press y") and s.heard("ERROR in the window"))
    assert s.window.warning.text() == NOT_CONFIRMED
    s.click(s.window.confirm)
    s.until(lambda: s.over)
    assert s.last[-1]["stop_confirmed_by"] == "owner"


@pytest.mark.parametrize("how", ["dragged off", "right button"])
def test_an_abandoned_press_does_not_time_a_later_click(shown, monkeypatch, how):
    s = shown()
    s.ready()
    pressed = []
    monkeypatch.setattr(s.panel, "press", lambda key, at: pressed.append((key, at)))
    button = LEFT if how == "dragged off" else Qt.MouseButton.RightButton
    QTest.mousePress(s.window.confirm, button)
    QTest.mouseRelease(s.window.confirm, button, pos=QPoint(-50, -50) if how == "dragged off" else QPoint(5, 5))
    assert pressed == []
    time.sleep(0.05)
    before = time.monotonic()
    s.window.confirm.click()  # as VoiceOver does
    assert [key for key, _ in pressed] == ["y"] and pressed[0][1] >= before


@pytest.mark.parametrize("how", ["button", "letter"])
def test_the_owner_confirms_the_standstill(shown, how):
    s = shown("stays-stopping")
    s.going()
    assert not s.window.confirm.isVisible() and s.window.warning.text() == ""
    s.click(s.window.stop)
    s.until(lambda: s.window.confirm.isVisible())
    assert s.window.warning.text() == NOT_CONFIRMED
    s.click(s.window.confirm) if how == "button" else QTest.keyClick(s.window, "y")
    s.until(lambda: s.window.new_run.isEnabled())
    assert not s.window.confirm.isVisible() and s.window.warning.text() == ""
    assert s.sim.commands == [START, STOP] and s.last[-1]["stop_confirmed_by"] == "owner"
    s.window.close()
    assert s.code() == 1


def test_closing_waits_for_the_owner(shown):
    s = shown("stays-stopping")
    s.going()
    s.window.close()
    s.until(lambda: s.window.confirm.isVisible())
    assert s.window.isVisible() and s.window.heading.text().startswith("NOT CLOSED YET")
    assert s.window.warning.text() == NOT_CONFIRMED
    s.click(s.window.confirm)
    assert s.code() == 1


@pytest.mark.parametrize("how", ["close", "quit"])
def test_closing_an_unstarted_run_sends_nothing(shown, how):
    s = shown()
    s.ready()
    s.window.close() if how == "close" else s.app.sendEvent(s.app, QEvent(QEvent.Type.Quit))
    assert s.code() == 0 and s.sim.commands == []


# --- errors in the window ---


@pytest.mark.parametrize("where", ["slot", "timer", "filter"])
def test_an_error_in_the_window_stops_the_belt(shown, monkeypatch, where):
    def broken(*_args):
        raise ValueError("it is broken")

    s = shown()
    s.going()
    with monkeypatch.context() as m:
        if where == "slot":
            m.setattr(s.window.faster, "_act", broken)
            s.click(s.window.faster)
        elif where == "timer":
            m.setattr(window, "reading_texts", broken)
        else:
            m.setattr(window, "_is_space", broken)
            s.window.faster.setFocus()
            QTest.keyClick(s.window.faster, Qt.Key.Key_Space)
        s.until(lambda: STOP in s.sim.commands)
        s.pump(0.15)
    s.until(lambda: s.over and s.heard("ERROR in the window: ValueError: it is broken."))
    assert s.sim.commands == [START, STOP]
    errors = [e for e in s.last if e["kind"] == "window-error"]
    assert len(errors) == len(s.printed) == 1, s.printed
    assert "broken" in errors[0]["traceback"] and "Traceback" in s.printed[0]
    assert sum("ERROR in the window" in t for t in s.all()) == 1
    assert "error in the window" in s.last[-1]["outcome"] and s.last[-1]["exit"] == 1


# --- the command line ---


def test_the_command(monkeypatch, tmp_path, capsys):
    calls = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(window, "run", lambda link, **k: calls.append((link, k)) or 0)
    for name in cli.SIMULATED:
        assert cli.main(["window", *(["--simulate", name] if name else [])]) == 0
        link, options = calls[-1]
        assert link.simulated and link.as_real and link.reports_set_speed == (name != "too-fast")
        assert options == {"cap": 10.0, "recordings": Path("recordings"), "workouts": WorkoutSettings(), "simulate": name}
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 5\n")
    assert cli.main(["window"]) == 0 and calls[-1][1]["cap"] == 5.0
    n = len(calls)
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 11\n")
    assert cli.main(["window"]) == 1 and "Nothing was sent" in capsys.readouterr().out
    assert len(calls) == n


def test_the_command_for_the_real_treadmill(monkeypatch, tmp_path, capsys):
    calls, scans, links = [], [], []

    async def scan(timeout, prefixes):
        scans.append((timeout, prefixes))
        return [LIKELY]

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(window, "run", lambda treadmill, **k: calls.append((treadmill, k)) or 0)
    monkeypatch.setattr(cli, "scan", scan)
    monkeypatch.setattr(cli, "BleakLink", links.append)
    monkeypatch.setattr(cli, "_at_a_terminal", lambda: False)
    assert cli.main(["window", "--real"]) == 1
    assert capsys.readouterr().out == "--real needs a person at an interactive terminal. Nothing was sent.\n"
    monkeypatch.setattr(cli, "_at_a_terminal", lambda: True)
    assert cli.main(["window", "--real", "--simulate", "countdown"]) == 1
    assert "cannot be used with --real. Nothing was sent." in capsys.readouterr().out
    for extra in (["--name", "x"], ["--index", "0"]):
        with pytest.raises(SystemExit):
            cli.main(["window", "--real", *extra])
    assert calls == []
    (tmp_path / "config.toml").write_text('[speed]\nmax_kmh = 5\n[scan]\nname_prefixes = ["XY-"]\n')
    assert cli.main(["window", "--real", "--timeout", "2"]) == 0
    ((real, options),) = calls
    assert options == {"cap": 5.0, "recordings": Path("recordings"), "workouts": WorkoutSettings(), "simulate": None}
    assert scans == links == []  # only the window asks for them
    assert asyncio.run(real.scan()) == [LIKELY] and scans == [(2.0, ("XY-",))] and real.scan_time == 2.0
    assert real.is_likely(Device("XY-1", "A")) and not real.is_likely(LIKELY)
    real.link_to("ADDR-9")
    assert links == ["ADDR-9"]
    assert real.conditions is cli.RUN_SAFETY_CONDITIONS and real.confirmation is cli.CONFIRMATION
    assert real.close_other_apps is cli.CLOSE_OTHER_APPS and list(real.details) == cli._run_details(5.0)


WITHOUT = """
import sys
sys.modules["PySide6"] = None
from treadmill import cli
sys.exit(cli.main(sys.argv[1:]))
"""


def test_without_pyside_only_the_window_is_missing(tmp_path):
    def call(*argv):
        return subprocess.run([sys.executable, "-c", WITHOUT, *argv], cwd=tmp_path, capture_output=True, text=True)

    missing = call("window")
    assert missing.returncode == 1 and "needs PySide6" in missing.stdout and missing.stderr == ""
    assert call("fitshow-status").returncode == 0
    assert "needs an interactive terminal" in call("run").stdout


def test_the_other_commands_never_import_pyside():
    code = "import sys; from treadmill import cli, panel, terminal; sys.exit(any('PySide6' in m for m in sys.modules))"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


# --- the whole command ---


APP = """
import contextlib, fcntl, functools, os, sys, termios, threading, time
fcntl.ioctl(0, termios.TIOCSCTTY, 0)  # so that Ctrl-C and a closed terminal send signals
from treadmill import cli, panel, session, window
from treadmill.simulator import SimulatedTreadmill
from PySide6.QtCore import QTimer
import bleak
def refuse(*a, **k): raise AssertionError("real Bluetooth")
bleak.BleakClient.__init__ = bleak.BleakScanner.__init__ = refuse
session.CAFFEINATE = os.environ["FAKE_CAFFEINATE"]
Popen = session.subprocess.Popen
def popen(*a, **k):
    process = Popen(*a, **k)
    with open("awake", "a") as f: print(process.pid, file=f)
    return process
session.subprocess.Popen = popen
window.FROZEN_AFTER = 3.0
window.run = functools.partial(
    window.run, poll_interval=0.05, watch_time=0.3, plug_interval=1.0, try_timeout=0.5, let_go_after=0.3)
cli.SimulatedTreadmill = functools.partial(SimulatedTreadmill, tick=0.1, latency=0)
say = panel.Panel.say
def tell(self, text, *a, **k):
    with open("said.log", "a") as f: f.write(text + "\\n")
    say(self, text, *a, **k)
panel.Panel.say = tell
class Window(window.Window):  # does what the test writes into `todo`
    bad = ""
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.todo = QTimer(self, interval=10)
        self.todo.timeout.connect(self.do)
        self.todo.start()
    def paintEvent(self, event):
        if self.bad == "paint": raise ValueError("broken")
    def refresh(self):
        if self.bad == "refresh": raise ValueError("broken")
        super().refresh()
    def _filtered(self, event):
        if self.bad == "filter": raise ValueError("broken")
        return super()._filtered(event)
    def do(self):
        if os.path.exists("todo"):
            with open("todo") as f: text = f.read()
            os.remove("todo")
            exec(text, {"w": self, "time": time, "os": os})
window.Window = Window
if "--real" in sys.argv:  # stand-ins; "slow" in the folder: what they do never ends
    import asyncio
    from treadmill.devices import Device
    async def scan(timeout, prefixes):
        print("scan", file=open("calls", "a"))
        while os.path.exists("slow"): await asyncio.sleep(0.01)
        return [Device("LJJ-071B9F", "ADDR-1")]
    class Link(SimulatedTreadmill):
        simulated = False
        def __init__(self, address):
            super().__init__(**{**cli.LIKE_REAL, "tick": 0.1, "latency": 0})
            print("link", address, file=open("calls", "a"))
        async def connect(self, on_drop):
            print("connect", file=open("calls", "a"))
            while os.path.exists("slow"): await asyncio.sleep(0.01)
            await super().connect(on_drop)
        async def write(self, data):
            print("write", file=open("calls", "a"))
            await super().write(data)
    cli.scan, cli.BleakLink = scan, Link
code = cli.main(sys.argv[1:])
left = [t.name for t in threading.enumerate() if t is not threading.main_thread() and not t.daemon]
os.write(1, f"LEFT OVER: {left}\\n".encode()) if left else None
sys.exit(code)
"""


class App:
    """The command in a process of its own, on a pseudo-terminal, without a screen."""

    def __init__(self, folder, *argv):
        self.folder, self.out = folder, b""
        fake = folder / "caffeinate"
        fake.write_text("#!/bin/sh\necho $$ \"$@\" > flags\nexec sleep 60\n")
        fake.chmod(0o755)
        self.fd, slave = pty.openpty()
        self.process = subprocess.Popen(
            [sys.executable, "-c", APP, "window", *argv], cwd=folder, stdin=slave, stdout=slave, stderr=slave,
            start_new_session=True, env={**os.environ, "FAKE_CAFFEINATE": str(fake)},
        )
        os.close(slave)
        self.open = True

    def read(self):
        while self.open and select.select([self.fd], [], [], 0.01)[0]:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                return
            if not data:
                return
            self.out += data

    def until(self, text, timeout=20):
        end, log = time.monotonic() + timeout, self.folder / "said.log"
        while not (log.exists() and text in log.read_text()):
            self.read()
            assert time.monotonic() < end and self.process.poll() is None, (text, log.exists() and log.read_text(), self.out.decode())
            time.sleep(0.01)
        return self

    def do(self, code):
        (self.folder / "new").write_text(code)
        (self.folder / "new").rename(self.folder / "todo")
        return self

    def done(self):
        """Wait until the window has begun what it was told."""
        end = time.monotonic() + 10
        while (self.folder / "todo").exists():
            assert time.monotonic() < end
            time.sleep(0.005)
        return self

    def going(self):
        self.until("Ready").do("w.start.click()")
        return self.until("it reports running")

    def send(self, how):
        if how == "ctrl-c":
            os.write(self.fd, b"\x03")
        elif how == "closed":
            os.close(self.fd)
            self.open = False
        else:
            self.process.send_signal(getattr(signal, how))
        return self

    def exit(self, timeout=20):
        end = time.monotonic() + timeout
        while self.process.poll() is None:
            self.read()
            if time.monotonic() > end:
                self.process.kill()
                raise AssertionError(f"still running:\n{self.out.decode()}")
            time.sleep(0.01)
        self.read()
        assert "LEFT OVER" not in self.out.decode()
        awake = self.folder / "awake"  # only while there is a run
        pids = awake.read_text().split() if awake.exists() else []
        assert bool(pids) == (self.folder / "recordings").exists()
        for pid in pids:
            with pytest.raises(ProcessLookupError):
                os.kill(int(pid), 0)
        return self.process.returncode

    def entries(self):
        return recordings(self.folder / "recordings")[-1]


@pytest.fixture
def start(tmp_path):
    apps = []

    def begin(*argv):
        apps.append(App(tmp_path, *argv))
        return apps[-1]

    yield begin
    for a in apps:
        if a.process.poll() is None:
            a.process.kill()
        a.process.wait()
        if a.open:
            os.close(a.fd)


WAYS = ["ctrl-c", "closed", "SIGHUP", "SIGTERM", "SIGTSTP", "SIGQUIT"]


@pytest.mark.parametrize("how, frozen", [*((how, False) for how in WAYS), ("ctrl-c", True), ("SIGTERM", True), ("closed", True)])
def test_every_way_out_stops_the_belt(start, how, frozen):
    a = start().going()
    if frozen:
        a.do("time.sleep(2)").done()
    at = time.time()
    a.send(how)
    assert a.exit() == 0
    assert commands(a.entries()) == [START, STOP]
    stop = [e for e in a.entries() if e["kind"] == "command"][-1]
    assert stop["since_stop_ms"] < 500 and datetime.fromisoformat(stop["t"]).timestamp() - at < 0.7
    assert a.entries()[-1]["stop_confirmed"] is True
    if how != "closed":
        assert "The run is complete." in a.out.decode() and "Recording: " in a.out.decode()


def test_every_signal_leaves_again():
    left = []

    class Stub:
        def leave(self, at):
            left.append(at)

    with window.leave_on_signals(Stub()):
        for n in (1, 2, 3):
            os.kill(os.getpid(), signal.SIGTERM)
            end = time.monotonic() + 5
            while len(left) < n:  # one at a time: what arrives together counts once
                assert time.monotonic() < end
                time.sleep(0.005)


def test_a_window_that_hangs_for_good_is_ended(start):
    a = start().going()
    a.do("time.sleep(60)").done().send("SIGTERM")
    assert a.exit(15) == 1
    assert commands(a.entries()) == [START, STOP] and a.entries()[-1]["stop_confirmed"] is True
    assert "did not respond" in a.out.decode() and "The run is complete." in a.out.decode()


def test_a_window_that_hangs_does_not_hide_the_advice_while_leaving(start):
    a = start("--simulate", "stays-stopping").going()
    a.do("time.sleep(60)").done().send("ctrl-c").until("press y")
    end = time.monotonic() + 5
    while "Look at the belt" not in a.out.decode() or "PULL THE POWER PLUG" not in a.out.decode():
        a.read()
        assert time.monotonic() < end and a.process.poll() is None, a.out.decode()
    assert commands(a.entries()) == [START, STOP]


@pytest.mark.parametrize("how", ["close", "SIGTERM"])
def test_closing_with_nothing_started(start, how):
    a = start().until("Ready")
    began = time.monotonic()
    a.do("w.close()") if how == "close" else a.send(how)
    assert a.exit() == 0 and time.monotonic() - began < 3
    assert commands(a.entries()) == [] and "never started the belt" in a.out.decode()


@pytest.mark.parametrize("how", ["SIGHUP", "close"])
def test_a_treadmill_that_stays_on_stopping_keeps_the_window(start, how):
    a = start("--simulate", "stays-stopping").going()
    a.do("w.close()") if how == "close" else a.send(how)
    a.until("press y")
    time.sleep(1)  # much longer than a closed terminal would wait
    assert a.process.poll() is None
    a.do("w.confirm.click()")
    assert a.exit() == 1 and a.entries()[-1]["stop_confirmed_by"] == "owner"
    assert commands(a.entries()) == [START, STOP]


def test_closing_without_a_connection(start):
    a = start("--simulate", "link-drops").going().until("CONNECTION LOST")
    a.do("w.close()")
    assert a.exit() == 1 and commands(a.entries()) == [START]
    assert PULL_THE_PLUG in a.out.decode()


def test_a_drop_and_two_attempts_in_the_whole_app(start, tmp_path):
    a = start("--simulate", "link-drops").going().until("CONNECTION LOST")
    time.sleep(0.2)  # until the window has shown it
    a.do("w.refresh(); w.reconnect.click()").until("Could not reconnect")
    time.sleep(0.2)
    a.do("w.refresh(); w.reconnect.click()").until("The belt is moving")
    time.sleep(0.2)
    a.do("w.refresh(); w.faster.click()").until("took over 1.8").do("w.refresh(); w.stop.click()").until("The run is complete.")
    a.do("w.close()")
    a.exit()
    assert commands(a.entries()) == [START, speed(1.8), STOP]
    rows = the_csv(tmp_path / "workouts")  # exactly one
    (drop,) = of(rows, "disconnect")
    assert "have a gap" in drop["detail"] and len(of(rows, "reconnect")) == 2
    failed, worked = of(rows, "reconnect-result")
    assert "connected=False" in failed["detail"] and "cannot be reached" in failed["detail"]
    assert "connected=True" in worked["detail"]
    assert drop["time"] < failed["time"] < worked["time"] and drop["distance_m"] == worked["distance_m"]
    assert "gap: the connection was lost once" in rows[-1]["detail"]


def test_the_mac_and_its_screen_are_kept_awake_until_the_run_is_over(start, tmp_path):
    def awake():
        end, flags = time.monotonic() + 5, tmp_path / "flags"
        while not (flags.exists() and flags.read_text().endswith("\n")) and time.monotonic() < end:
            time.sleep(0.01)  # macOS can take a while over the first start of a new script
        pid, *flags = flags.read_text().split()
        assert flags == ["-d", "-i", "-w", str(a.process.pid)]
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return False
        return True

    a = start("--simulate", "link-drops").going()
    assert awake()
    a.until("CONNECTION LOST")
    time.sleep(0.2)
    assert awake()
    a.do("w.refresh(); w.reconnect.click()").until("Could not reconnect")
    time.sleep(0.2)
    assert awake()
    a.do("w.refresh(); w.reconnect.click()").until("The belt is moving")
    time.sleep(0.2)
    a.do("w.refresh(); w.stop.click()").until("The run is complete.")
    end = time.monotonic() + 5
    while awake():  # the window is still open
        assert time.monotonic() < end
        time.sleep(0.01)
    assert a.process.poll() is None
    a.do("w.close()")
    a.exit()


def test_a_drop_while_closing_prints_the_advice(start):
    a = start("--simulate", "stays-stopping").going().do("w.close()").until("Stop was accepted")
    a.do("w.panel._loop.call_soon_threadsafe(w.panel._link.drop)")
    assert a.exit() == 1 and PULL_THE_PLUG in a.out.decode()


@pytest.mark.parametrize("what", ["raise ValueError('broken')", "w.bad = 'paint'; w.update()", "w.bad = 'filter'", "w.bad = 'refresh'"])
def test_a_window_that_breaks(start, what):
    a = start().going().do(what).until("The run ended early: an error in the window: ValueError")
    a.until("Recording: ")
    time.sleep(0.3)
    assert a.process.poll() is None  # the error can be read
    a.do("w.close()")
    assert a.exit() == 1
    out = a.out.decode()
    assert "did not respond" not in out  # it closed by itself
    assert out.count("ERROR in the window: ValueError: broken. If") == 1 == out.count("Traceback (most recent"), out
    errors = [e for e in a.entries() if e["kind"] == "window-error"]
    assert len(errors) == 1 and "Traceback" in errors[0]["traceback"]
    assert commands(a.entries()) == [START, STOP]


@pytest.mark.parametrize("how", ["exit(5)", "quit()"])
def test_a_window_that_goes_away_by_itself(start, how):
    a = start().going().do(f"from PySide6.QtWidgets import QApplication; QApplication.{how}")
    assert a.exit() == 0 and "The run is complete." in a.out.decode()
    assert commands(a.entries()) == [START, STOP]


def test_a_window_whose_event_loop_ended_can_still_confirm(start):
    a = start("--simulate", "stays-stopping").going()
    a.do("from PySide6.QtWidgets import QApplication; QApplication.exit(5)").until("press y")
    time.sleep(0.5)  # until the window has shown it
    a.do("assert w.confirm.isVisible(); w.confirm.click()")
    assert a.exit() == 1 and a.entries()[-1]["stop_confirmed_by"] == "owner"
    assert commands(a.entries()) == [START, STOP]


def test_a_paused_terminal_holds_up_nothing(start):
    a = start().going()
    os.write(a.fd, b"\x13")  # Ctrl-S
    a.do("raise ValueError('broken')").until("ended early").do("w.close()")
    assert a.exit() == 1 and commands(a.entries()) == [START, STOP]
    assert "Traceback" not in a.out.decode()  # it really was paused


# --- the real treadmill, with stand-ins ---


@pytest.fixture
def staged(shown):
    """A window for the real treadmill; its first scan has ended, unless it hangs."""

    def make(*results, hangs=False, **faults):
        real = Real(*results, **faults)
        real.hangs = hangs
        s = shown(link=real.treadmill)
        s.real, s.stage = real, s.window.stage
        if not hangs:
            s.until(lambda: s.stage.scan_again.isEnabled())
        return s

    return make


def page(s):
    return {s.stage._run_page: "run", s.stage._list_page: "list", s.stage._confirm_page: "confirm"}[s.stage.currentWidget()]


def rows(s):
    return [s.stage.devices.item(n).text() for n in range(s.stage.devices.count())]


def pick(s, row=0):
    devices = s.stage.devices
    QTest.mouseClick(devices.viewport(), LEFT, pos=devices.visualItemRect(devices.item(row)).center())
    s.click(s.stage.go_on)
    assert page(s) == "confirm"


def confirm(s, text=cli.CONFIRMATION, how="button"):
    """Key by key, as a person types."""
    s.window.activateWindow()
    s.until(s.stage.typed.hasFocus)
    for letter in text:
        QTest.keyClick(s.stage.typed, letter)
    s.click(s.stage.connect_button) if how == "button" else QTest.keyClick(s.stage.typed, Qt.Key.Key_Return)


def test_both_windows_say_which_treadmill_they_drive(shown, staged):
    s = shown()
    assert "SIMULATED" in s.window.windowTitle() and "SIMULATED" in s.window.notice.text()
    assert s.window.stage is None and s.window.another is None and s.window.findChildren(window.QLineEdit) == []
    w = staged().window
    assert "REAL" in w.windowTitle() and "REAL" in w.notice.text()
    assert "SIMULATED" not in w.windowTitle() + w.notice.text()


@pytest.mark.parametrize("how", ["button", "return"])
def test_a_whole_real_run_sends_what_the_terminal_sends(staged, tmp_path, monkeypatch, how):
    s = staged()
    assert page(s) == "list" and s.real.scans == 1
    pick(s)
    confirm(s, how=how)
    assert page(s) == "run" and s.stage.typed.text() == "" and not s.stage.typed.hasFocus()
    s.going()
    (sim,) = s.real.sims
    s.click(s.window.faster)
    s.until(lambda: s.heard("took over 1.8"))
    s.click(s.window.stop)
    s.until(lambda: s.window.new_run.isEnabled())
    assert s.real.linked == [LIKELY.address] and s.last[0]["simulated"] is False

    keys, said, codes = [], [], []

    @contextlib.contextmanager
    def keyboard(on_key):
        keys.append(on_key)
        yield True

    monkeypatch.setattr(terminal, "Keyboard", keyboard)
    monkeypatch.setattr(terminal.Screen, "write", lambda self, item: said.append(str(item)))
    other = NotSimulated(**{**cli.LIKE_REAL, "tick": 0.02, "latency": 0})
    run = threading.Thread(target=lambda: codes.append(
        terminal.run(other, cap=10.0, recordings=tmp_path / "terminal", simulate=None, **FAST)))
    run.start()
    whole_run(None, lambda k, at: keys[-1](k, at), lambda text: any(text in x for x in list(said)), lambda: not run.is_alive())
    assert sim.commands == other.commands == [START, speed(1.8), STOP] and codes == [0]


def test_the_list_marks_likely_ones_and_selects_none(staged):
    s = staged([LIKELY, Device(None, "ADDR-3"), OTHER])
    first, nameless, other = rows(s)
    assert "LJJ-071B9F" in first and "ADDR-1" in first and "likely" in first
    assert "(no name)" in nameless and "ADDR-3" in nameless and "likely" not in nameless + other
    assert s.stage.other_apps.text() == cli.CLOSE_OTHER_APPS
    assert s.stage.devices.selectedIndexes() == [] and not s.stage.go_on.isEnabled()
    s.stage.devices.setFocus()  # Qt makes the first row the current one
    s.pump(0.1)
    assert s.stage.devices.selectedIndexes() == [] and not s.stage.go_on.isEnabled()
    s.stage._go_on()
    assert page(s) == "list"
    pick(s, 2)
    assert "Headphones (ADDR-2)" in s.stage.details.text()


def test_names_of_strangers_are_plain_text():
    d = Device("<b>x</b>\n\u202eLJJ   <- likely treadmill" + "y" * 300, "ADDR")
    name, address = window.device_row(d, False).split("\n")
    assert name.startswith("<b>x</b>") and "\u202e" not in name and len(name) < 70 and address == "ADDR"
    assert "\n" not in window.shown_name(d) and all(
        window.shown_name(Device(blank, "A")) == "(no name)" for blank in (None, "", "   ", "\xa0 ")
    )


def test_what_a_scan_says():
    def text(**scan):
        return window.scan_text(panel.ScanView(1, **scan), lambda d: d == LIKELY)

    assert "allow it" in text(running=True)
    assert text(problem="It is off.") == "It is off."
    assert "No Bluetooth device was found" in text() and CHECK_BEFORE_RECONNECT in text() and "scan again" in text()
    assert "None of these looks like a treadmill" in text(devices=(OTHER,)) and CHECK_BEFORE_RECONNECT in text(devices=(OTHER,))
    assert "None" not in text(devices=(LIKELY, OTHER))


def test_a_scan_that_finds_nothing_or_fails_can_be_repeated(staged):
    s = staged([], OSError("odd"), [OTHER])
    assert "No Bluetooth device was found" in s.stage.status.text() and rows(s) == []
    s.click(s.stage.scan_again)
    assert "Scanning" in s.stage.status.text() and not s.stage.scan_again.isEnabled()
    s.until(lambda: "OSError: odd" in s.stage.status.text())
    s.click(s.stage.scan_again)
    s.until(lambda: len(rows(s)) == 1)
    assert "None of these" in s.stage.status.text()
    pick(s)  # pickable all the same
    assert s.real.linked == []


def test_a_scan_that_hangs_leaves_the_window_alive(staged):
    s = staged(hangs=True)
    began = time.monotonic()
    s.pump(0.2)
    assert time.monotonic() - began < 0.5 and "allow it" in s.stage.status.text()
    s.click(s.window.stop)
    s.until(lambda: s.heard("NOT CONNECTED, so Stop was not sent"))
    s.window.close()
    assert s.code() == 0 and s.real.linked == []


def test_the_confirmation_shows_everything_the_terminal_shows(staged):
    s = staged([Device("LJJ-071B9F", "3F2504E0-4F89-11D3-9A0C-0305E82C3301")])
    pick(s)
    assert s.window.size() == s.window.minimumSize()
    assert s.stage.conditions.text() == cli.RUN_SAFETY_CONDITIONS
    assert "LJJ-071B9F (3F2504E0-4F89-11D3-9A0C-0305E82C3301)" in s.stage.details.text()
    for line in cli._run_details(10.0):
        assert line in s.stage.details.text().splitlines()
    assert cli.CONFIRMATION in s.stage.prompt.text()
    for label in (s.stage.conditions, s.stage.details, s.stage.prompt):
        assert label.isVisible() and label.text() == label.full_text and label.font().pixelSize() >= 11


@pytest.mark.parametrize("name", ["y" * 250, "W" * 250, "long name " * 25])
def test_a_very_long_name_hides_nothing_of_the_confirmation(staged, name):
    address = "3F2504E0-4F89-11D3-9A0C-0305E82C3301"
    s = staged([Device(name, address)])
    pick(s)
    details = s.stage.details
    assert s.window.size() == s.window.minimumSize()
    assert details.text() == details.full_text and details.font().pixelSize() >= 11
    first, *others = details.text().splitlines()
    assert first.startswith(f"Treadmill: {name[:20]}") and f"({address})" in first
    assert others == cli._run_details(10.0)


def test_every_warning_fits_in_the_real_window(staged):
    s = staged()
    pick(s)
    confirm(s)
    s.ready()
    w, view = s.window, s.panel.view()
    place = lambda widget: QRect(widget.mapTo(w, QPoint(0, 0)), widget.size())
    with pytest.MonkeyPatch.context() as m:
        for alert in WARNINGS:
            m.setattr(s.panel, "view", lambda: replace(view, alert=alert))
            w.refresh()
            s.pump()
            assert w.size() == w.minimumSize() and w.warning.isVisible() and w.rect().contains(place(w.warning))
            assert w.warning.text() == w.warning.full_text == alert
            assert not place(w.warning).intersects(place(w.start)) and not place(w.warning).intersects(place(w.stop))


def test_the_loss_fits_in_the_real_window_and_moves_nothing(staged, monkeypatch):
    s = staged()
    assert s.window.connection.text() == "NOT CONNECTED"
    pick(s)
    confirm(s)
    s.ready()
    w, showing, places = s.window, [None], set()
    monkeypatch.setattr(s.panel, "view", lambda: showing[0])
    place = lambda widget: QRect(widget.mapTo(w, QPoint(0, 0)), widget.size()).getRect()
    for v in views():
        showing[0] = v
        w.refresh()
        w.layout().activate()
        for text in (w.connection, w.heading, w.notice, *w.values):
            assert text.text() == text.full_text
        assert w.connection.font().pixelSize() >= 11
        assert all(c.fontMetrics().horizontalAdvance(c.text()) <= c.width() for c in w.captions)
        watched = [w.start, w.faster, w.slower, w.stop, w.new_run, w.reconnect, w.another, w.warning, *w.captions, *w.values]
        places.add(tuple(map(place, watched)))
    assert len(places) == 1 and w.size() == w.minimumSize() and w.height() <= 800
    assert place(w.reconnect) == place(w.new_run)


def test_the_real_treadmill_is_reconnected_with_one_click(staged):
    s = staged()
    pick(s)
    confirm(s)
    s.going()
    (s.sim,) = s.real.sims
    lose(s)
    n = len(s.sim.writes)
    s.click(s.window.reconnect)
    s.until(lambda: "THE BELT IS MOVING" in s.window.heading.text())
    s.pump(0.2)
    assert s.real.scans == 1 and s.real.linked == [LIKELY.address] and page(s) == "run"
    assert s.sim._connection == 2 and set(s.sim.writes[n:]) <= set(QUESTIONS)
    s.click(s.window.stop)
    s.until(lambda: s.window.new_run.isEnabled())
    assert s.sim.commands == [START, STOP]


@pytest.mark.parametrize("text", ["", "The belt may move", "the belt may move ", " the belt may move"])
@pytest.mark.parametrize("how", ["button", "return"])
def test_a_wrong_text_connects_nothing(staged, text, how):
    s = staged()
    pick(s)
    confirm(s, text, how)
    s.until(lambda: s.heard("Not confirmed"))
    assert page(s) == "confirm" and s.real.linked == [] and s.stage.typed.text() == text
    confirm(s)  # what was typed is selected, so this replaces it
    assert page(s) == "run" and s.real.linked == [LIKELY.address]


def test_no_other_button_or_key_connects(staged):
    s = staged([LIKELY], [LIKELY])
    every_key = "sudry \r\t"

    def try_everything(widgets):
        for w in widgets:
            for k in every_key:
                QTest.keyClick(w, k)
            for k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space, Qt.Key.Key_Escape, Qt.Key.Key_Down):
                QTest.keyClick(w, k)
        for w in widgets:
            if isinstance(w, QPushButton):
                s.click(w)
                s.pump()

    w, st = s.window, s.stage
    QTest.mouseDClick(st.devices.viewport(), LEFT, pos=st.devices.visualItemRect(st.devices.item(0)).center())
    assert page(s) == "list"
    always = [w.stop, w.new_run, w.another, w.confirm, w.messages, w]
    try_everything([*always, st.devices, st.scan_again, w.start, w.faster, w.slower])
    s.until(lambda: st.scan_again.isEnabled())
    pick(s)
    try_everything([*always, st.typed, st.connect_button, w.start, w.faster, w.slower, st.back])
    assert page(s) == "list"
    s.pump(0.1)
    assert s.real.linked == [] and s.panel.choosing and not s.folder.exists()


def test_space_types_in_the_field_and_is_stop_everywhere_else(staged, monkeypatch):
    s = staged()
    pressed = []
    real_press = s.panel.press
    monkeypatch.setattr(s.panel, "press", lambda key, at: pressed.append(key) or real_press(key, at))
    s.stage.devices.setFocus()
    QTest.keyClick(s.stage.devices, Qt.Key.Key_Space)
    assert pressed == [" "] and s.stage.devices.selectedIndexes() == []
    pick(s)
    s.until(s.stage.typed.hasFocus)
    for letter in "s u ":
        QTest.keyClick(s.stage.typed, letter)
    assert s.stage.typed.text() == "s u " and pressed == [" "]
    s.stage.back.setFocus()
    QTest.keyClick(s.stage.back, Qt.Key.Key_Space)
    assert pressed == [" ", " "] and page(s) == "confirm"
    s.until(lambda: s.heard("NOT CONNECTED, so Stop was not sent"))


def test_space_is_stop_even_if_the_window_still_shows_the_field(staged, monkeypatch):
    s = staged()
    pick(s)
    s.until(s.stage.typed.hasFocus)
    pressed = []
    monkeypatch.setattr(s.panel, "press", lambda key, at: pressed.append(key))
    monkeypatch.setattr(s.window, "refresh", lambda: None)  # late
    assert s.panel.connect(LIKELY, cli.CONFIRMATION)  # not by the window's button
    assert page(s) == "confirm" and s.stage.typed.hasFocus()
    QTest.keyClick(s.stage.typed, Qt.Key.Key_Space)
    QTest.keyClick(s.stage.typed, "s")
    assert pressed == [" ", "s"] and s.stage.typed.text() == ""


def test_going_back_and_scanning_again_forget_the_pick(staged):
    s = staged()
    pick(s)
    confirm(s, "the belt may mov")
    s.click(s.stage.back)
    assert page(s) == "list" and s.stage.devices.selectedIndexes() == [] and not s.stage.go_on.isEnabled()
    pick(s)
    assert s.stage.typed.text() == ""
    s.stage.typed.undo()
    assert s.stage.typed.text() == ""
    s.panel.scan_again()  # with the confirmation in view
    s.until(lambda: page(s) == "list")
    assert s.stage._picked is None
    s.stage._connect()
    assert s.real.linked == []


def test_connecting_is_shown_and_then_why_it_failed(staged):
    s = staged()
    gate = threading.Event()

    class Slow(NotSimulated):
        async def connect(self, on_drop):
            while not gate.is_set():
                await asyncio.sleep(0.005)
            await super().connect(on_drop)

    made = []

    def link_to(address):
        made.append((address, Slow(**{**cli.LIKE_REAL, "tick": 0.02, "latency": 0})))
        made[-1][1].refuses = 1
        return made[-1][1]

    s.panel.real = replace(s.real.treadmill, link_to=link_to)
    pick(s)
    confirm(s)
    s.until(lambda: s.window.heading.text() == "Connecting ...")
    s.pump(0.1)
    assert s.window.heading.text() == "Connecting ..." and not s.window.another.isEnabled()
    gate.set()
    s.until(lambda: s.window.another.isEnabled())
    text = s.window.heading.text()
    assert text.startswith("Not connected: ") and "cannot be reached" in text and CHECK_BEFORE_RECONNECT in text
    s.click(s.window.new_run)  # again, without typing
    s.until(lambda: s.window.heading.text() == "Connected. The belt was not started")
    assert [address for address, _ in made] == [LIKELY.address] and made[0][1].commands == []


def test_another_treadmill_is_confirmed_anew(staged):
    s = staged(missing=["fff0"])
    pick(s)
    confirm(s)
    s.until(lambda: s.window.another.isEnabled())
    assert "this device is missing" in s.window.heading.full_text
    s.click(s.window.another)
    s.until(lambda: page(s) == "list" and s.stage.scan_again.isEnabled())
    assert s.stage.devices.selectedIndexes() == [] and not s.window.new_run.isEnabled()
    for row in (0, 1):  # the same one too
        pick(s, row)
        assert s.stage.typed.text() == ""
        s.click(s.stage.connect_button)
        assert page(s) == "confirm"
        s.click(s.stage.back)
    assert s.real.linked == [LIKELY.address]
    pick(s, 1)
    confirm(s)
    assert s.real.linked == [LIKELY.address, OTHER.address]


def test_a_second_real_run_waits_for_start(staged):
    s = staged()
    pick(s)
    confirm(s)
    s.going()
    s.click(s.window.stop)
    s.until(lambda: s.window.new_run.isEnabled())
    s.click(s.window.new_run)
    s.until(lambda: s.window.heading.text().startswith("Connected"))
    s.pump(0.2)
    (sim,) = s.real.sims
    assert s.real.scans == 1 and sim.commands == [START, STOP]
    s.click(s.window.start)
    s.until(lambda: sim.commands == [START, STOP, START])


def test_headings_of_the_real_treadmill():
    v = replace(panel.NEW, choosing=True)
    assert "NOT CONNECTED" in window.heading(v) and window.heading(replace(v, leaving=True)) == "CLOSING"
    over = replace(panel.NEW, over=True, can_go_again=True)
    assert window.heading(replace(over, not_connected="why")) == "Not connected: why"
    assert "messages" in window.heading(over)


def test_stop_is_there_at_every_real_stage(staged):
    s = staged()
    w, st = s.window, s.stage
    places = []

    def place(widget):
        return QRect(widget.mapTo(w, QPoint(0, 0)), widget.size())

    def check():
        s.pump(0.06)
        assert w.size() == w.minimumSize() and w.height() <= 800
        places.append(place(w.stop))
        assert w.stop.isVisible() and w.stop.isEnabled() and w.rect().contains(places[-1])
        for b in w.findChildren(QPushButton):
            if b is not w.stop and b.isVisible():
                assert w.stop.width() * w.stop.height() > 3 * b.width() * b.height()
                assert w.rect().contains(place(b)) and not place(b).intersects(places[-1])

    check()
    go_on = place(st.go_on)
    scan_again = place(st.scan_again)
    pick(s)
    check()
    connect = place(st.connect_button)
    # A double click does one thing: what goes on never lies over what it leads to.
    assert not go_on.intersects(place(st.back)) and not go_on.intersects(connect) and not scan_again.intersects(place(st.back))
    confirm(s)
    check()
    assert not place(w.start).intersects(connect) and not place(w.start).intersects(go_on)
    s.going()
    check()
    s.click(w.stop)
    s.until(lambda: w.new_run.isEnabled())
    check()
    assert not place(w.another).intersects(place(w.start))
    assert len({(r.x(), r.y(), r.width(), r.height()) for r in places}) == 1


@pytest.mark.parametrize("how", ["close", "ctrl-c", "SIGTERM", "closed"])
@pytest.mark.parametrize("stage", ["scanning", "confirming", "connecting"])
def test_leaving_the_real_window_before_a_connection(start, tmp_path, stage, how):
    slow, calls = tmp_path / "slow", tmp_path / "calls"
    if stage == "scanning":
        slow.touch()
    a = start("--real")

    def called(what):
        end = time.monotonic() + 20
        while not (calls.exists() and what in calls.read_text()):
            a.read()
            assert time.monotonic() < end and a.process.poll() is None, a.out.decode()
            time.sleep(0.01)

    called("scan")
    if stage != "scanning":
        a.do(
            "import PySide6.QtCore as C\n"
            "def go():\n"
            "    if not w.stage.devices.count(): return C.QTimer.singleShot(20, go)\n"
            "    w.stage.devices.item(0).setSelected(True); w.stage.go_on.click(); print('confirming', file=open('calls', 'a'))\n"
            "go()"
        )
        called("confirming")
    if stage == "connecting":
        slow.touch()
        a.do("w.stage.typed.setText('the belt may move'); w.stage.connect_button.click()")
        called("connect\n")
    began = time.monotonic()
    a.do("w.close()") if how == "close" else a.send(how)
    assert a.exit() == 0 and time.monotonic() - began < 3
    log = calls.read_text()
    assert "write" not in log and ("link" in log) == (stage == "connecting")
    if stage == "connecting":
        assert panel.TRY_AGAIN not in a.out.decode() and panel.TRY_AGAIN not in (tmp_path / "said.log").read_text()


def test_the_whole_command_for_the_real_treadmill(start, tmp_path):
    a = start("--real")
    a.do(
        "import PySide6.QtCore as C\n"
        "def go():\n"
        "    if not w.stage.devices.count(): return C.QTimer.singleShot(20, go)\n"
        "    w.stage.devices.item(0).setSelected(True); w.stage.go_on.click()\n"
        "    w.stage.typed.setText('the belt may move'); w.stage.connect_button.click()\n"
        "go()"
    )
    a.going().send("ctrl-c")
    assert a.exit() == 0 and commands(a.entries()) == [START, STOP] and a.entries()[0]["simulated"] is False
    assert (tmp_path / "calls").read_text().count("link ADDR-1") == 1


def test_a_script_cannot_open_the_real_window(tmp_path):
    for stdin in (subprocess.DEVNULL, None):
        fd, slave = pty.openpty()
        code = "import sys; from treadmill import cli; cli.scan = cli.BleakLink = None; sys.exit(cli.main(['window', '--real']))"
        done = subprocess.run(
            [sys.executable, "-c", code], cwd=tmp_path, stdin=slave if stdin is None else stdin, capture_output=True,
            text=True, timeout=60,
        )
        os.close(fd), os.close(slave)
        assert done.returncode == 1 and "needs a person" in done.stdout and done.stderr == ""
