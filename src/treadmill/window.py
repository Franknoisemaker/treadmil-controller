"""The window of a run: buttons, keys, readings and every message. The only module that needs PySide6.

It decides nothing about the treadmill: each button and key goes to `panel.Panel` as the key
that the terminal would give to the run, and what it shows is asked from there.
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
    QApplication, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from treadmill.control import STANDSTILL_KEY, Link
from treadmill.panel import Panel, View
from treadmill.recording import BackgroundWriter
from treadmill.session import STOP_KEY, STOP_SIGNALS
from treadmill.terminal import FASTER_KEY, RECONNECT_KEY, SLOWER_KEY, START_KEY, KeyParser

POLL_MS = 50
MESSAGES_AT_ONCE = 200  # so that a flood of them leaves room for the owner's clicks
LATEST_PRESS = 600.0  # seconds; an event that claims to be older has a clock of its own
PRINT_TIMEOUT = 2.0  # a paused terminal must not keep the app running
FROZEN_AFTER = 5.0  # seconds from the end of everything until a window that hangs is given up
NO_BREAK_SPACE = "\xa0"  # Option+Space on a Mac
_LETTERS = {START_KEY, FASTER_KEY, SLOWER_KEY, STANDSTILL_KEY, RECONNECT_KEY}
_COMMAND_KEYS = (
    Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier | Qt.KeyboardModifier.AltModifier
)


def press_time(timestamp_ms: int) -> float:
    """When a press happened, by `time.monotonic()`. A busy window gets its events late."""
    now, at = time.monotonic(), timestamp_ms / 1000
    return at if 0 <= now - at <= LATEST_PRESS else now


# --- what it says ------------------------------------------------------------


def heading(v: View) -> str:
    """Where the run stands, in one or two lines."""
    r = v.run.readings
    if v.leaving and not v.over:
        if r.lost or not (v.run.started or v.run.stopping):
            return "CLOSING: disconnecting"
        if r.can_confirm:
            return "NOT CLOSED YET: the treadmill does not confirm the stop. Do you see the belt stand still?"
        return "CLOSING as soon as the stop is confirmed"
    if v.over:
        if v.can_go_again:
            return "The run has ended" + (", and its stop was confirmed" if v.stop_confirmed else "")
        return "The run has ended. STOP WAS NOT CONFIRMED: check the belt, then close the window" if not v.leaving else "CLOSING"
    if r.reconnecting:
        return "NOT CONNECTED, reconnecting ... The readings are OLD"
    if r.lost:
        return f"NOT CONNECTED: press {RECONNECT_KEY} to reconnect. The readings are OLD"
    if v.run.connecting:
        return "Connecting ..."
    if r.silent:
        return "NO DATA from the treadmill: the readings are OLD"
    if v.run.stopping:
        return "STOPPING: waiting until the stop is confirmed"
    if v.run.ended:
        return "The run is ending"
    return "Run in progress" if v.run.started else "Connected. The belt was not started"


def reading_texts(v: View) -> tuple[str, str, str, str]:
    """State, set speed, elapsed time and the speed that waits."""
    r = v.run.readings
    return (
        r.state,
        "unknown" if r.set_kmh is None else f"{r.set_kmh:.1f} km/h",
        "unknown" if r.elapsed_s is None else f"{r.elapsed_s // 60}:{r.elapsed_s % 60:02}",
        "none" if r.waiting_kmh is None else f"{r.waiting_kmh:.1f} km/h",
    )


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


class Window(QWidget):
    def __init__(self, panel: Panel) -> None:
        super().__init__()
        self._panel = panel
        self._parser = KeyParser()
        self.setWindowTitle("Treadmill" + (" (SIMULATED)" if panel.simulated else ""))

        which = f" ({panel.simulate})" if panel.simulate else ""
        self.notice = Fitted(24, 15, bold=True)
        self.notice.show_text(f"SIMULATED treadmill{which}: nothing will move." if panel.simulated else "")
        self.heading = Fitted(44, 19, bold=True)
        self.warning = Fitted(130, 20, bold=True)
        self.values = [Fitted(46, 36, bold=True) for _ in range(4)]

        def key(key: str) -> Callable[[float], None]:
            return lambda at: panel.press(key, at)

        self.start = Button(f"Start  ({START_KEY})", key(START_KEY))
        self.faster = Button(f"Faster  ({FASTER_KEY})", key(FASTER_KEY))
        self.slower = Button(f"Slower  ({SLOWER_KEY})", key(SLOWER_KEY))
        self.stop = StopButton(key(STOP_KEY))
        self.confirm = Button(f"The belt stands still  ({STANDSTILL_KEY})", key(STANDSTILL_KEY), height=40)
        keeps_space = self.confirm.sizePolicy()
        keeps_space.setRetainSizeWhenHidden(True)
        self.confirm.setSizePolicy(keeps_space)
        self.confirm.hide()
        self.new_run = Button("New run", lambda _at: panel.new_run(), height=40)
        self.messages = QPlainTextEdit(readOnly=True)
        self.messages.setMinimumHeight(90)
        # An open menu would swallow the first press on Stop.
        self.messages.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 12)
        layout.setSpacing(8)
        layout.addWidget(self.notice)
        layout.addWidget(self.heading)
        readings = QGridLayout()
        readings.setVerticalSpacing(0)
        for n, caption in enumerate(("State", "Set to", "Elapsed time", "Waiting to be sent")):
            row, column = n // 2 * 2, n % 2
            readings.addWidget(QLabel(caption), row, column)
            readings.addWidget(self.values[n], row + 1, column)
            readings.setColumnStretch(column, 1)
        layout.addLayout(readings)
        layout.addWidget(self.warning)
        for row in ((self.start, self.faster, self.slower), (self.stop,), (self.confirm, self.new_run)):
            line = QHBoxLayout()
            for button in row:
                line.addWidget(button, 1)
            layout.addLayout(line)
        layout.addWidget(self.messages, 1)
        self.setMinimumSize(460, layout.minimumSize().height())
        self.resize(560, self.minimumHeight() + 60)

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
        self.confirm.setVisible(v.run.readings.can_confirm and not v.over)
        if said := self._panel.messages(MESSAGES_AT_ONCE):
            self.messages.appendPlainText("\n".join(said))  # scrolls only if the end was in view
        if v.alert != self.warning.full_text:
            self.warning.setStyleSheet(
                "background: #ffd800; color: black; border: 2px solid black; padding: 3px;" if v.alert else ""
            )
            self.warning.show_text(v.alert)
        self.new_run.setEnabled(v.can_go_again)
        self.heading.show_text(heading(v))
        for label, text in zip(self.values, reading_texts(v)):
            label.show_text(text)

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
            return _is_space(event)
        if kind == QEvent.Type.Quit and not self._panel.done:
            event.ignore()
            self._panel.leave(time.monotonic())
            return True
        return False

    def _key_pressed(self, event: QEvent) -> bool:
        at = press_time(event.timestamp())
        if _is_space(event):
            self._panel.press(STOP_KEY, at)
            return True
        text = event.text()
        if event.modifiers() & _COMMAND_KEYS or "\x1b" in text:
            return False
        for key in self._parser.feed(text.encode(errors="ignore"), at):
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


def run(link: Link, *, cap: float, recordings: Path, simulate: str | None = None, **timeouts: float) -> int:
    """Open the window, until the owner leaves; returns the exit code."""
    app = QApplication.instance() or QApplication(["treadmill"])
    app.setApplicationDisplayName("Treadmill")
    app.setQuitOnLastWindowClosed(False)
    panel = Panel(link, cap=cap, recordings=recordings, simulate=simulate, **timeouts)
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
