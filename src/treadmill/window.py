"""The window of a run: buttons, keys, readings and every message. The only module that needs PySide6.

It decides nothing about the treadmill: each button and key goes to `panel.Panel` as the key
that the terminal would give to the run, and what it shows is asked from there. For the real
treadmill it also shows the scan and the safety conditions; `Panel` checks the confirmation.
"""

from __future__ import annotations

import bisect
import os
import re
import signal
import socket
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QFont, QFontMetrics, QMouseEvent, QResizeEvent
from PySide6.QtWidgets import (
    QApplication, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit, QListWidget, QPlainTextEdit, QPushButton,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from treadmill.config import ESTIMATE, TREADMILL, WorkoutSettings
from treadmill.control import STANDSTILL_KEY, Link
from treadmill.devices import Device
from treadmill.panel import (
    ABOUT_TO_MOVE, ASKING, MOVING, NOT_CONNECTED, OTHERWISE, RESTING, SILENT, Panel, RealTreadmill, ScanView, View,
)
from treadmill.recording import BackgroundWriter
from treadmill.run import CHECK_BEFORE_RECONNECT, CONNECTED, CONNECTING, LOST, RECONNECTING
from treadmill.session import STOP_KEY, STOP_SIGNALS
from treadmill.terminal import FASTER_KEY, RECONNECT_KEY, SLOWER_KEY, START_KEY, KeyParser
from treadmill.workout import metres, minutes

POLL_MS = 50
MESSAGES_AT_ONCE = 200  # so that a flood of them leaves room for the owner's clicks
LATEST_PRESS = 600.0  # seconds; an event that claims to be older has a clock of its own
PRINT_TIMEOUT = 2.0  # a paused terminal must not keep the app running
FROZEN_AFTER = 5.0  # seconds from the end of everything until a window that hangs is given up
NO_BREAK_SPACE = "\xa0"  # Option+Space on a Mac
READINGS = 3  # so many of the values are the treadmill's: state, set speed and elapsed time
OLD = " (OLD)"
LONGEST_NAME = 40  # letters; even wide ones leave room for the address
_LETTERS = {START_KEY, FASTER_KEY, SLOWER_KEY, STANDSTILL_KEY, RECONNECT_KEY}
_COMMAND_KEYS = (
    Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier | Qt.KeyboardModifier.AltModifier
)


def press_time(timestamp_ms: int) -> float:
    """When a press happened, by `time.monotonic()`. A busy window gets its events late."""
    now, at = time.monotonic(), timestamp_ms / 1000
    return at if 0 <= now - at <= LATEST_PRESS else now


# --- what it says ------------------------------------------------------------


CONNECTION_TEXTS = {
    NOT_CONNECTED: "NOT CONNECTED",
    CONNECTING: "CONNECTING",
    CONNECTED: "CONNECTED",
    SILENT: "CONNECTED, NO DATA",
    LOST: "CONNECTION LOST",
    RECONNECTING: "CONNECTION LOST, RECONNECTING",
}


def heading(v: View) -> str:
    """Where the run stands, in one or two lines."""
    r = v.run.readings
    if v.choosing:
        return "CLOSING" if v.leaving else "NOT CONNECTED. First pick your treadmill, then confirm"
    if v.leaving and not v.over:
        if v.lost or r.lost or not (v.run.started or v.run.stopping):
            return "CLOSING: disconnecting"
        if r.can_confirm:
            return "NOT CLOSED YET: the treadmill does not confirm the stop. Do you see the belt stand still?"
        return "CLOSING as soon as the stop is confirmed"
    if v.over:
        if v.run.connecting and not v.leaving:
            return f"Not connected: {v.not_connected}" if v.not_connected else "Not connected. The messages say why"
        if v.can_go_again:
            return "The run has ended" + (", and its stop was confirmed" if v.stop_confirmed else "")
        return "The run has ended. STOP WAS NOT CONFIRMED: check the belt, then close the window" if not v.leaving else "CLOSING"
    if r.reconnecting:
        return "CONNECTION LOST, reconnecting ... The readings are OLD"
    if r.lost:
        return f"CONNECTION LOST: press Reconnect ({RECONNECT_KEY}). The readings are OLD"
    if v.run.connecting:
        return "Connecting ..."
    if r.silent:
        return "NO DATA from the treadmill: the readings are OLD"
    if v.run.stopping:
        return "STOPPING: waiting until the stop is confirmed"
    if v.run.ended:
        return "The run is ending"
    if v.run.found:
        return f"Connected again.\n{found_text(v)}"
    return "Run in progress" if v.run.started else "Connected. The belt was not started"


def found_text(v: View) -> str:
    """What the belt does after a reconnect. The speed is the one reported now, as in the readings."""
    speed = ". Its set speed is not known yet"
    if v.run.readings.set_kmh is not None:
        speed = f", set to {reading_texts(v)[1]}"
    return {
        ASKING: "The app is asking the treadmill for its state",
        MOVING: f"THE BELT IS MOVING{speed}",
        ABOUT_TO_MOVE: f"THE BELT IS ABOUT TO MOVE{speed}",
        RESTING: "The treadmill is at rest",
        OTHERWISE: f"The treadmill reports: {v.run.readings.state}",
    }[v.run.found]


def reading_texts(v: View) -> tuple[str, str, str, str]:
    """State, set speed, elapsed time and the speed that waits."""
    r = v.run.readings
    return (
        r.state,
        "unknown" if r.set_kmh is None else f"{r.set_kmh:.1f} km/h",
        "unknown" if r.elapsed_s is None else f"{r.elapsed_s // 60}:{r.elapsed_s % 60:02}",
        "none" if r.waiting_kmh is None else f"{r.waiting_kmh:.1f} km/h",
    )


def workout_texts(v: View) -> tuple[str, str]:
    """Running time and distance of the workout so far."""
    return minutes(v.running_s), metres(v.distance_m)


def log_text(v: View) -> str:
    """Where the workout's CSV is, or what is wrong with the CSV or a recording."""
    return v.log_problem or (f"Workout CSV: {v.csv}" if v.csv else "")


def shown_name(device: Device) -> str:
    """A stranger's device can have any name: not too long, no line breaks, nothing that turns the text around."""
    name = device.name or ""
    if not name.strip():
        return "(no name)"
    name = name if len(name) <= LONGEST_NAME else f"{name[:LONGEST_NAME]}…"
    return "".join(c if c.isprintable() else "\N{REPLACEMENT CHARACTER}" for c in name)


def device_row(device: Device, likely: bool) -> str:
    """The name has a line of its own, so that no name can pass for the mark."""
    return f"{shown_name(device)}\n{device.address}" + ("   <- likely treadmill" if likely else "")


def scan_text(scan: ScanView, is_likely: Callable[[Device], bool]) -> str:
    if scan.running:
        return "Scanning for Bluetooth devices ... If macOS asks whether this app may use Bluetooth, allow it."
    if scan.problem:
        return scan.problem
    if not scan.devices:
        return f"No Bluetooth device was found. {CHECK_BEFORE_RECONNECT} Then scan again."
    if not any(map(is_likely, scan.devices)):
        return f"None of these looks like a treadmill. {CHECK_BEFORE_RECONNECT} Then scan again, or pick one anyway."
    return 'Pick your treadmill, then press "Go on". Likely ones come first. Nothing is connected yet.'


# --- its parts ---------------------------------------------------------------


class Fitted(QLabel):
    """Text of any length in a fixed height: the type gets smaller until all of it fits."""

    SMALLEST = 9
    MARGIN = 6

    def __init__(self, height: int, largest: int, *, bold: bool = False) -> None:
        super().__init__()
        self._largest, self._bold = largest, bold
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setIndent(0)
        self.setMargin(0)
        self.setFixedHeight(height)
        # Otherwise the text would decide the width, and everything would move with it.
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.full_text = ""

    def show_text(self, text: str) -> None:
        if text != self.full_text:
            self.full_text = text
            self._fit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        text = self.full_text
        for size in range(self._largest, self.SMALLEST - 1, -1):
            font = QFont(self.font())
            font.setPixelSize(size)
            font.setBold(self._bold)
            if self._fits(text, font):
                break
        else:  # cut at the beginning, because what to do comes last
            full = text
            cut = bisect.bisect_left(range(len(full)), True, key=lambda n: self._fits(f"… {full[n:]}", font))
            text = f"… {full[cut:]}"
        self.setFont(font)
        self.setText(text)

    def _fits(self, text: str, font: QFont) -> bool:
        room = self.contentsRect().adjusted(self.MARGIN, 2, -self.MARGIN, -2)
        flags = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft
        needed = QFontMetrics(font).boundingRect(QRect(0, 0, room.width(), 10_000), flags, text)
        return needed.width() <= room.width() and needed.height() <= room.height()


class Button(QPushButton):
    """Acts on a click, and passes on when it was pressed."""

    def __init__(self, text: str, act: Callable[[float], None], height: int = 48) -> None:
        super().__init__(text)
        self._act = act
        self._pressed_at: float | None = None
        self.setMinimumHeight(height)
        self.clicked.connect(self._clicked)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._pressed_at = press_time(event.timestamp())
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)  # clicks, if it was let go on the button
        self._pressed_at = None

    def _clicked(self) -> None:
        self._act(time.monotonic() if self._pressed_at is None else self._pressed_at)

    def allow(self, allowed: bool) -> None:
        if not allowed:
            self._pressed_at = None  # Qt does not tell a disabled button that it was let go
        self.setEnabled(allowed)


class OnceButton(Button):
    """A double click counts as one: what the first click began may be over before the second."""

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        event.accept()


class StopButton(Button):
    """Acts as soon as any mouse button goes down on it."""

    STYLE = (
        "QPushButton { background: #c00000; color: white; border: 3px solid #700000; border-radius: 10px;"
        " font-size: 40px; font-weight: bold; }"
        "QPushButton:pressed { background: #700000; }"
    )

    def __init__(self, act: Callable[[float], None]) -> None:
        super().__init__("STOP  (Space)", act, height=110)
        self.setStyleSheet(self.STYLE)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._act(press_time(event.timestamp()))
        super().mousePressEvent(event)

    def _clicked(self) -> None:
        if self._pressed_at is None:  # without a mouse, such as by VoiceOver
            self._act(time.monotonic())


def _in_one_place(*widgets: QWidget) -> QGridLayout:
    """Each where the others are; at most one of them may be visible."""
    place = QGridLayout()
    for widget in widgets:
        _keep_space(widget)
        place.addWidget(widget, 0, 0)
    return place


def _keep_space(widget: QWidget) -> None:
    """Hidden or not, nothing else moves."""
    policy = widget.sizePolicy()
    policy.setRetainSizeWhenHidden(True)
    widget.setSizePolicy(policy)


def _row(*cells: QWidget | QLayout | None) -> QHBoxLayout:
    """Cells of the same width; None leaves one empty."""
    line = QHBoxLayout()
    for cell in cells:
        if isinstance(cell, QLayout):
            line.addLayout(cell, 1)
        else:
            line.addWidget(QWidget() if cell is None else cell, 1)
    return line


def _page() -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    return page, layout


class Stage(QStackedWidget):
    """For the real treadmill: the list and the confirmation, in the place of the run's readings and Start.

    In the bottom rows nothing that goes on lies over Start, or over what comes next: a double click does one thing.
    """

    HEIGHT = 408

    def __init__(self, panel: Panel, real: RealTreadmill, run_page: QWidget) -> None:
        super().__init__()
        self._panel, self._real, self._run_page = panel, real, run_page
        self._scan = ScanView()  # as shown
        self._picked: Device | None = None
        self.setFixedHeight(self.HEIGHT)

        self._list_page, layout = _page()
        self.other_apps = Fitted(24, 13, bold=True)
        self.other_apps.show_text(real.close_other_apps)
        self.status = Fitted(56, 14)
        self.devices = QListWidget()
        self.devices.setSpacing(3)
        self.devices.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.devices.itemSelectionChanged.connect(self._selected)
        self.go_on = Button("Go on", lambda _at: self._go_on())
        self.scan_again = Button("Scan again", lambda _at: self._scan_again())
        layout.addWidget(self.other_apps)
        layout.addWidget(self.status)
        layout.addWidget(self.devices, 1)
        layout.addLayout(_row(None, self.go_on, self.scan_again))

        self._confirm_page, layout = _page()
        self.conditions = Fitted(260, 14)
        self.conditions.show_text(real.conditions)
        self.details = Fitted(62, 14, bold=True)
        self.prompt = Fitted(20, 13)
        self.prompt.show_text(f'To connect, type "{real.confirmation}" here. Nothing connects before that.')
        self.back = Button("Back to the list", lambda _at: self._back())
        self.typed = QLineEdit()
        self.typed.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.typed.setMinimumHeight(32)
        self.typed.returnPressed.connect(self._connect)
        self.connect_button = Button("Connect", lambda _at: self._connect())
        layout.setSpacing(6)
        for text in (self.conditions, self.details, self.prompt):
            layout.addWidget(text)
        layout.addLayout(_row(self.back, self.typed, self.connect_button))

        for page in (self._run_page, self._list_page, self._confirm_page):
            self.addWidget(page)

    @property
    def typing(self) -> bool:
        """Keys belong to the text field. Asked of the panel, because what is shown may be older than a run."""
        return self.typed.hasFocus() and self._panel.choosing

    def show_view(self, v: View) -> None:
        if not v.choosing:
            self._forget()
            self.setCurrentWidget(self._run_page)
            return
        if v.scan != self._scan:
            if v.scan.number != self._scan.number:
                self._forget()
            self._scan = v.scan
            self.devices.clear()
            self.devices.addItems([device_row(d, self._real.is_likely(d)) for d in v.scan.devices])
            self.status.show_text(scan_text(v.scan, self._real.is_likely))
        self.scan_again.setEnabled(not v.scan.running)
        self._selected()
        self.setCurrentWidget(self._confirm_page if self._picked else self._list_page)

    def _forget(self) -> None:
        self._picked = None
        self.typed.setText("")  # unlike `clear`, this cannot be undone
        self.typed.clearFocus()

    def _selected(self) -> None:
        self.go_on.setEnabled(bool(self.devices.selectedIndexes()))

    def _go_on(self) -> None:
        # Not the current row: Qt makes the first one current as soon as the list gets the focus.
        if rows := self.devices.selectedIndexes():
            self._picked = device = self._scan.devices[rows[0].row()]
            self.details.show_text(
                "\n".join([f"Treadmill: {shown_name(device)} ({device.address}).", *self._real.details])
            )
            self.setCurrentWidget(self._confirm_page)
            self.typed.setFocus()

    def _back(self) -> None:
        self._forget()
        self.devices.clearSelection()
        self.setCurrentWidget(self._list_page)

    def _scan_again(self) -> None:
        self._panel.scan_again()
        self.show_view(self._panel.view())

    def _connect(self) -> None:
        if self._picked is None:
            return
        if self._panel.connect(self._picked, self.typed.text()):
            self.show_view(self._panel.view())
        else:
            self.typed.setFocus()
            self.typed.selectAll()


class Window(QWidget):
    def __init__(self, panel: Panel) -> None:
        super().__init__()
        self._panel = panel
        self._parser = KeyParser()
        self._old = False  # the readings are marked as old
        self.setWindowTitle(f"Treadmill ({'SIMULATED' if panel.simulated else 'REAL'})")

        which = f" ({panel.simulate})" if panel.simulate else ""
        top = 24 if panel.real else 36  # beside the connection, what is simulated needs two lines
        self.notice = Fitted(top, 15, bold=True)
        self.connection = Fitted(top, 15, bold=True)
        self.connection.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.notice.show_text(
            f"SIMULATED treadmill{which}: nothing will move." if panel.simulated else "REAL treadmill: the belt can move."
        )
        self.heading = Fitted(60 if panel.real else 44, 19, bold=True)
        self.warning = Fitted(226 if panel.real else 130, 20, bold=True)
        self.log = Fitted(34, 12)
        self.values = [Fitted(46, 36, bold=True) for _ in range(6)]

        def key(key: str) -> Callable[[float], None]:
            return lambda at: panel.press(key, at)

        self.start = Button(f"Start  ({START_KEY})", key(START_KEY))
        self.faster = Button(f"Faster  ({FASTER_KEY})", key(FASTER_KEY))
        self.slower = Button(f"Slower  ({SLOWER_KEY})", key(SLOWER_KEY))
        self.stop = StopButton(key(STOP_KEY))
        self.confirm = Button(f"The belt stands still  ({STANDSTILL_KEY})", key(STANDSTILL_KEY), height=40)
        _keep_space(self.confirm)
        self.confirm.hide()
        self.new_run = Button("New run", lambda _at: panel.new_run(), height=40)
        # In the place of New run, which is never possible while the connection is lost.
        self.reconnect = OnceButton(f"Reconnect  ({RECONNECT_KEY})", key(RECONNECT_KEY), height=40)
        self.reconnect.hide()
        self.another = Button("Another treadmill", lambda _at: panel.another_treadmill(), height=40) if panel.real else None
        self.messages = QPlainTextEdit(readOnly=True)
        self.messages.setMinimumHeight(48)
        # An open menu would swallow the first press on Stop.
        self.messages.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 12)
        layout.setSpacing(8)
        layout.addLayout(_row(self.notice, self.connection))
        layout.addWidget(self.heading)
        layout.addWidget(self.log)  # outside the stage, so that a problem shows at every one
        readings = QGridLayout()
        readings.setVerticalSpacing(0)
        distance = {ESTIMATE: "Distance (estimate)", TREADMILL: "Distance (treadmill)"}.get(panel.distance_kind, "Distance")
        texts = ("State", "Set to", "Elapsed time", "Waiting to be sent", "Total running time", distance)
        self.captions = [QLabel(text) for text in texts]
        for n, caption in enumerate(self.captions):
            row, column = n // 3 * 2, n % 3
            # Otherwise its text would decide the width of the column.
            caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            readings.addWidget(caption, row, column)
            readings.addWidget(self.values[n], row + 1, column)
            readings.setColumnStretch(column, 1)
        run_page, run_layout = _page() if panel.real else (None, layout)
        run_layout.addLayout(readings)
        run_layout.addWidget(self.warning)
        run_layout.addLayout(_row(self.start, self.faster, self.slower))
        self.stage = Stage(panel, panel.real, run_page) if panel.real else None
        if self.stage:
            layout.addWidget(self.stage)
        layout.addLayout(_row(self.stop))
        layout.addLayout(_row(self.confirm, _in_one_place(self.new_run, self.reconnect), *([self.another] if self.another else [])))
        layout.addWidget(self.messages, 1)
        width = 640 if panel.real else 460  # the lines of the safety conditions are long
        self.setMinimumSize(width, layout.minimumSize().height())
        self.resize(max(560, width), self.minimumHeight() + 60)

        self.refresh()
        QApplication.instance().installEventFilter(self)
        self._timer = QTimer(self, interval=POLL_MS)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def shut(self) -> None:
        """Nothing of it reacts any more."""
        self._timer.stop()
        QApplication.instance().removeEventFilter(self)
        self.hide()

    # --- showing ---

    def _tick(self) -> None:
        if self._panel.done:  # first, so that an error below cannot keep the window open
            QApplication.exit(0)
            return
        self.refresh()

    def refresh(self) -> None:
        v = self._panel.view()
        # First what the owner needs most, in case something below raises every time.
        self._show_connection(v)
        self.confirm.setVisible(v.run.readings.can_confirm and not v.over)
        if said := self._panel.messages(MESSAGES_AT_ONCE):
            self.messages.appendPlainText("\n".join(said))  # scrolls only if the end was in view
        if v.alert != self.warning.full_text:
            self.warning.setStyleSheet(
                "background: #ffd800; color: black; border: 2px solid black; padding: 3px;" if v.alert else ""
            )
            self.warning.show_text(v.alert)
        if log_text(v) != self.log.full_text:  # not the yellow of the plug warning
            self.log.setStyleSheet("background: #5b2c83; color: white;" if v.log_problem else "")
            self.log.show_text(log_text(v))
        self.new_run.setEnabled(v.can_go_again)
        if self.stage:
            self.another.setEnabled(v.can_go_again)
            self.stage.show_view(v)
        self.heading.show_text(heading(v))
        for label, text in zip(self.values, (*reading_texts(v), *workout_texts(v))):
            label.show_text(text)

    def _show_connection(self, v: View) -> None:
        """Whether it stands, which readings are old because of it, and what can be pressed. Stop always can."""
        text = CONNECTION_TEXTS[v.connection]
        if text != self.connection.full_text:
            self.connection.setStyleSheet("background: #c00000; color: white;" if v.lost else "")
            self.connection.show_text(text)
        for button in (self.start, self.faster, self.slower):
            button.allow(not v.lost)
        reconnecting = v.lost and not v.over
        self.reconnect.allow(v.connection == LOST and not v.over and not v.leaving)
        self.new_run.setVisible(not reconnecting)
        self.reconnect.setVisible(reconnecting)
        if v.old != self._old:
            self._old = v.old
            for caption, value in list(zip(self.captions, self.values))[:READINGS]:
                caption.setText(f"{caption.text()}{OLD}" if v.old else caption.text().removesuffix(OLD))
                value.setStyleSheet("color: #808080;" if v.old else "")

    # --- keys, closing ---

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Every event of the app comes here first; True: it goes no further."""
        try:
            return self._filtered(event)
        except Exception:
            # Left to PySide, an error for every event would pile up until nothing in the window works any more.
            sys.excepthook(*sys.exc_info())
            return event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease)  # no Space on a button

    def _filtered(self, event: QEvent) -> bool:
        kind = event.type()
        if kind == QEvent.Type.KeyPress:
            return self._key_pressed(event)
        if kind == QEvent.Type.KeyRelease:
            return _is_space(event) and not self._typing
        if kind == QEvent.Type.Quit and not self._panel.done:
            event.ignore()
            self._panel.leave(time.monotonic())
            return True
        return False

    @property
    def _typing(self) -> bool:
        return self.stage is not None and self.stage.typing

    def _key_pressed(self, event: QEvent) -> bool:
        if self._typing:
            return False
        at = press_time(event.timestamp())
        if _is_space(event):
            self._panel.press(STOP_KEY, at)
            return True
        text = event.text()
        if event.modifiers() & _COMMAND_KEYS or "\x1b" in text:
            return False
        for key in self._parser.feed(text.encode(errors="ignore"), at):
            if key == RECONNECT_KEY and event.isAutoRepeat():
                continue  # one press is one attempt, however long the key is held
            self._panel.press(key, at)
        return text.lower() in _LETTERS

    def closeEvent(self, event: QCloseEvent) -> None:
        event.ignore()
        if self._panel.done:
            event.accept()
        else:
            self._panel.leave(time.monotonic())


def _is_space(event: QEvent) -> bool:
    text = event.text()
    return event.key() in (Qt.Key.Key_Space, Qt.Key.Key_nobreakspace) or STOP_KEY in text or NO_BREAK_SPACE in text


# --- errors, signals, output -------------------------------------------------


class Errors:
    """What happens when the window's own code raises: first Stop, then everything else."""

    def __init__(self, panel: Panel, show: Callable[[str], None]) -> None:
        self._panel, self._print = panel, show

    def __call__(self, kind: type[BaseException], error: BaseException, where: TracebackType | None) -> None:
        self._panel.window_failed(kind.__name__, time.monotonic())
        try:
            # PySide repeats an error that was not cleared, and puts its own words before it each time.
            what = re.split(r"Error calling Python override of \S+: ", str(error))[-1].strip("'\"")
            details = "".join(traceback.format_exception(kind, error, where))
        except Exception as e:
            what = details = f"(it cannot be described: {type(e).__name__})"
        text = (
            f"ERROR in the window: {kind.__name__}: {what}. If this run started the belt and the treadmill is "
            "connected, the app sends Stop. If the belt moves, pull the power plug."
        )
        if self._panel.report_error(text, details):
            self._print(f"{details.rstrip()}\n{text}")


@contextmanager
def leave_on_signals(panel: Panel) -> Iterator[None]:
    """Each of STOP_SIGNALS leaves, even while the window hangs.

    Python runs a handler only once the main thread gets to it. The byte it writes to the
    wakeup socket comes at once, and a thread of its own waits for that.
    """
    waiting, woken_by = socket.socketpair()
    woken_by.setblocking(False)

    def watch() -> None:
        while waiting.recv(4096):
            panel.leave(time.monotonic())

    watcher = threading.Thread(target=watch, name="signals", daemon=True)
    previous_fd = signal.set_wakeup_fd(woken_by.fileno(), warn_on_full_buffer=False)
    previous = {s: signal.signal(s, lambda *_: None) for s in STOP_SIGNALS}
    watcher.start()
    try:
        yield
    finally:
        for s, old in previous.items():
            signal.signal(s, old if old is not None else signal.SIG_DFL)
        signal.set_wakeup_fd(previous_fd)
        woken_by.close()
        watcher.join()
        waiting.close()


def _write_out(text: str) -> None:
    """Past Python's buffer: at its exit it would wait for a paused terminal, or fail on a closed one."""
    data = f"{text}\n".encode(errors="replace")
    while data:
        data = data[os.write(1, data) :]


def _print_farewell(panel: Panel, printer: BackgroundWriter) -> None:
    for text in panel.farewell():
        printer.put(text)


def _give_up_a_frozen_window(panel: Panel, gone: threading.Event, printer: BackgroundWriter) -> None:
    """Once the belt was stopped and nothing else is left, a window that hangs is ended too.

    Until then, what is said since the owner left is printed as it comes: a window that hangs does not show it.
    """
    while not panel.join(0.05):
        _print_farewell(panel, printer)
    _print_farewell(panel, printer)
    if not gone.wait(FROZEN_AFTER):
        printer.put("The window did not respond, so the app was ended.")
        printer.close(PRINT_TIMEOUT)
        os._exit(1)


# --- the command -------------------------------------------------------------


def run(
    treadmill: Link | RealTreadmill, *, cap: float, recordings: Path, workouts: WorkoutSettings,
    simulate: str | None = None, **timeouts: float,
) -> int:
    """Open the window, until the owner leaves; returns the exit code."""
    app = QApplication.instance() or QApplication(["treadmill"])
    app.setApplicationDisplayName("Treadmill")
    app.setQuitOnLastWindowClosed(False)
    panel = Panel(treadmill, cap=cap, recordings=recordings, workouts=workouts, simulate=simulate, **timeouts)
    printer = BackgroundWriter(_write_out)
    errors = Errors(panel, printer.put)
    window = Window(panel)
    gone = threading.Event()
    keeper = threading.Thread(target=_give_up_a_frozen_window, args=(panel, gone, printer), daemon=True)
    previous_hook, sys.excepthook = sys.excepthook, errors
    try:
        with leave_on_signals(panel):
            try:
                panel.start()
                keeper.start()
                window.show()
                window.raise_()
                window.activateWindow()
                app.exec()
            except Exception as e:
                errors(type(e), e, e.__traceback__)
            finally:
                # Normally everything is over by now. If not, the window still works until the belt was
                # stopped: the owner may have to confirm the standstill.
                if not panel.done:
                    panel.leave(time.monotonic())
                while panel.started and not panel.join(0.05):
                    try:
                        app.processEvents()
                    except Exception as e:
                        errors(type(e), e, e.__traceback__)
                gone.set()
                window.shut()
    finally:
        sys.excepthook = previous_hook
    if keeper.ident:
        keeper.join()
    _print_farewell(panel, printer)
    printer.close(PRINT_TIMEOUT)
    return panel.exit_code
