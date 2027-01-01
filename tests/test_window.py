"""The window itself, without a screen; the whole command in a process of its own."""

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

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from test_panel import Driven, commands, recordings, speed  # noqa: E402
from treadmill import cli, window  # noqa: E402
from treadmill.control import CANNOT_STOP, NOT_CONFIRMED, PULL_THE_PLUG  # noqa: E402
from treadmill.fitshow import START, STOP  # noqa: E402
from treadmill.panel import NOTHING_YET, TOO_LATE, View  # noqa: E402
from treadmill.run import Readings  # noqa: E402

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


# --- layout ---


WARNINGS = (
    "", PULL_THE_PLUG, CANNOT_STOP, NOT_CONFIRMED, SILENT, f"{PULL_THE_PLUG}\n{SILENT}",
    "Could not reconnect: simulated: the treadmill cannot be reached. Check that the treadmill is switched on and in "
    f"range, and that no other app (FitShow, Kinomap) is connected to it. {CANNOT_STOP} Press r to reconnect, or "
    f"Ctrl-C to leave.\n{SILENT}",
)
STATES = ("unknown", "idle", "running", "start countdown, 5 s left", "safety key pulled, or something as long")


def views():
    """Every state the window can show."""
    for state in STATES:
        known = Readings(state, 10.0, 35999, 12, 9.8, False)
        for r in (known, Readings(state, None, None, None, None, False), replace(known, can_confirm=True),
                  replace(known, lost=True), replace(known, lost=True, reconnecting=True), replace(known, silent=True)):
            for run in (replace(NOTHING_YET, readings=r), replace(NOTHING_YET, readings=r, connecting=False),
                        replace(NOTHING_YET, readings=r, connecting=False, started=True),
                        replace(NOTHING_YET, readings=r, connecting=False, started=True, stopping=True, ended=True)):
                for over, leaving, again in ((False, False, False), (False, True, False), (True, False, True),
                                             (True, False, False), (True, True, False)):
                    yield View(run, over, again, again, leaving, "")


def test_stop_is_always_there_and_nothing_moves(shown, monkeypatch):
    s = shown()
    s.ready()
    w = s.window
    buttons = w.findChildren(QPushButton)
    assert len(buttons) == 6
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
        for text in (w.heading, w.warning, *w.values, w.notice):
            assert text.text() == text.full_text and text.font().pixelSize() >= text.SMALLEST
        places.add(tuple((b.x(), b.y(), b.width(), b.height()) for b in [*buttons, w.messages, w.warning]))
    assert len(places) == 1
    others = [b for b in buttons if b is not w.stop]
    assert all(w.stop.width() * w.stop.height() > 3 * b.width() * b.height() for b in others)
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
    began = time.monotonic()
    s.window.warning.show_text("why " * 1000 + CANNOT_STOP)
    assert time.monotonic() - began < 0.5
    assert s.window.warning.text().endswith(CANNOT_STOP)


def test_what_is_not_known_is_called_unknown():
    assert window.reading_texts(View(NOTHING_YET, False, False, False, False, "")) == ("unknown", "unknown", "unknown", "none")
    r = Readings("running", 1.93, 75, 12, 2.4, False)
    v = View(replace(NOTHING_YET, readings=r), False, False, False, False, "")
    assert window.reading_texts(v) == ("running", "1.9 km/h", "1:15", "2.4 km/h")


def test_readings_are_labelled_and_there_is_no_distance(shown):
    s = shown()
    s.going()
    texts = [label.text().lower() for label in s.window.findChildren(window.QLabel)]
    assert "set to" in texts and not any("distance" in t or t.endswith(" m") for t in texts)
    assert not any("distance" in b.text().lower() for b in s.window.findChildren(QPushButton))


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
    def text(over=False, started=True, stopping=False, leaving=False, **readings):
        r = replace(NOTHING_YET.readings, **readings)
        run = replace(NOTHING_YET, readings=r, connecting=False, started=started, stopping=stopping, ended=stopping)
        return window.heading(View(run, over, False, False, leaving, ""))

    assert text() == "Run in progress"
    assert text(stopping=True) == "STOPPING: waiting until the stop is confirmed"
    assert text(stopping=True, leaving=True) == "CLOSING as soon as the stop is confirmed"
    assert text(started=False, leaving=True) == "CLOSING: disconnecting"
    assert text(lost=True, leaving=True) == "CLOSING: disconnecting"
    assert text(lost=True) == "NOT CONNECTED: press r to reconnect. The readings are OLD"
    assert text(lost=True, reconnecting=True) == "NOT CONNECTED, reconnecting ... The readings are OLD"
    assert text(silent=True) == "NO DATA from the treadmill: the readings are OLD"
    # Without a connection nothing is being stopped, whatever was asked for before.
    assert text(lost=True, stopping=True) == text(lost=True)
    assert text(lost=True, reconnecting=True, stopping=True) == text(lost=True, reconnecting=True)
    assert text(silent=True, stopping=True) == text(silent=True)
    assert text(over=True) == "The run has ended. STOP WAS NOT CONFIRMED: check the belt, then close the window"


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
        assert options == {"cap": 10.0, "recordings": Path("recordings"), "simulate": name}
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 5\n")
    assert cli.main(["window"]) == 0 and calls[-1][1]["cap"] == 5.0
    n = len(calls)
    (tmp_path / "config.toml").write_text("[speed]\nmax_kmh = 11\n")
    assert cli.main(["window"]) == 1 and "Nothing was sent" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["window", "--real"])
    assert len(calls) == n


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
        fake.write_text("#!/bin/sh\nexec sleep 60\n")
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
        pids = (self.folder / "awake").read_text().split()
        assert pids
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
