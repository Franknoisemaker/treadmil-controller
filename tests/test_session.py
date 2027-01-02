"""What belt tests and runs share: signals and staying awake."""

import asyncio
import os
import re
import signal
import subprocess
import sys
import threading
import time

import pytest

from treadmill import session
from treadmill.control import Controller
from treadmill.simulator import SimulatedTreadmill


@pytest.mark.parametrize("which", ["main", "other"])
def test_a_signal_wakes_an_idle_event_loop_whichever_thread_receives_it(which):
    async def main():
        controller = Controller(SimulatedTreadmill())
        asked = asyncio.get_running_loop().create_future()
        controller.owner_stop = lambda at: asked.done() or asked.set_result((at, time.monotonic()))
        sent = []

        def send():
            time.sleep(0.2)
            sent.append(time.monotonic())
            ident = threading.main_thread().ident if which == "main" else threading.get_ident()
            signal.pthread_kill(ident, signal.SIGINT)

        with session.stop_on_signals(controller):
            threading.Thread(target=send).start()
            at, seen = await asyncio.wait_for(asked, 5)
        assert at - sent[0] < 0.2 and seen - sent[0] < 0.2

    before = signal.getsignal(signal.SIGTERM)
    asyncio.run(main())
    assert signal.getsignal(signal.SIGTERM) is before
    assert signal.set_wakeup_fd(-1) == -1


def awake(said, body=lambda: None):
    async def main():
        with session.keep_awake(said.append):
            await asyncio.sleep(0)
            body()

    asyncio.run(main())


@pytest.mark.keeps_awake
def test_caffeinate_runs_in_its_own_session_and_ends_with_the_run(tmp_path, monkeypatch):
    fake, log = tmp_path / "caffeinate", tmp_path / "log"
    fake.write_text(f"#!/bin/sh\necho $$ \"$@\" > {log}\nexec sleep 30\n")
    fake.chmod(0o755)
    monkeypatch.setattr(session, "CAFFEINATE", str(fake))
    said, seen = [], []

    def body():
        end = time.monotonic() + 5
        while not (log.exists() and log.read_text().endswith("\n")) and time.monotonic() < end:
            time.sleep(0.01)
        pid, *args = log.read_text().split()
        seen.append(int(pid))
        assert args == ["-d", "-i", "-w", str(os.getpid())]
        assert os.getsid(int(pid)) == int(pid) != os.getsid(0)

    awake(said, body)
    assert said == []
    with pytest.raises(ProcessLookupError):
        os.kill(seen[0], 0)


def assert_warns(text):
    assert text.startswith("WARNING: could not keep the screen on and the Mac awake")
    for part in ("screen may go dark", "first press of Stop may then be lost", "may also go to sleep"):
        assert part in text


@pytest.mark.keeps_awake
def test_without_caffeinate_the_run_goes_on_with_a_warning(monkeypatch):
    monkeypatch.setattr(session, "CAFFEINATE", "/nowhere/caffeinate")
    said = []
    awake(said, lambda: said.append("went on"))
    assert_warns(said[0])
    assert said[1:] == ["went on"]


@pytest.mark.keeps_awake
def test_a_caffeinate_that_ends_at_once_is_told(monkeypatch):
    monkeypatch.setattr(session, "CAFFEINATE", "/usr/bin/false")
    said = []

    async def main():
        with session.keep_awake(said.append):
            await asyncio.sleep(1.2)

    asyncio.run(main())
    assert len(said) == 1 and "ended with code 1" in said[0]
    assert_warns(said[0])


BOTH = {"PreventUserIdleDisplaySleep", "PreventUserIdleSystemSleep"}
a_mac = pytest.mark.skipif(sys.platform != "darwin", reason="pmset is a Mac's")


def assertions(pid):
    """What macOS says that caffeinate holds for this process."""
    found, kind = set(), None
    for line in subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True).stdout.splitlines():
        if m := re.search(r"\(caffeinate\).* (\w+) named:", line):
            kind = m[1]
        elif re.search(rf"on behalf of Process ID {pid}\b", line):
            found.add(kind)
    return found


def become(pid, expected):
    """Wait until macOS lists just these."""
    end = time.monotonic() + 5
    while assertions(pid) != expected and time.monotonic() < end:
        time.sleep(0.05)
    return assertions(pid) == expected


@pytest.mark.keeps_awake
@a_mac
def test_the_mac_itself_says_that_it_and_its_screen_stay_awake():
    seen = []
    awake([], lambda: seen.append(become(os.getpid(), BOTH)))
    assert seen == [True] and assertions(os.getpid()) == set()


AWAKE = """
import asyncio
from treadmill import session
async def main():
    with session.keep_awake(print):
        await asyncio.sleep(60)
asyncio.run(main())
"""


@pytest.mark.keeps_awake
@a_mac
def test_a_killed_app_keeps_nothing_awake():
    app = subprocess.Popen([sys.executable, "-c", AWAKE])
    try:
        assert become(app.pid, BOTH)
    finally:
        app.kill()
        app.wait()
    assert become(app.pid, set())
