"""Limits and frame reading, against literals from ftms-bytes.md."""

import re
from pathlib import Path

import pytest

from treadmill import ftms
from treadmill.gatt import Char, Service, full_uuid

CAPTURE = Path(__file__).parent.parent / "docs/hardware/captures/2026-12-27-idle-listen.txt"


def h(text):
    return bytes.fromhex(text)


def test_every_tenth_converts_exactly():
    for tenths in range(16, 101):
        assert ftms.speed_units(tenths / 10) == tenths * 10  # 2.3 * 100 as a float gives 229.99...


@pytest.mark.parametrize("kmh", [655.35, 1000, 1e300, 10**400])
def test_absurd_speed_still_reaches_the_cap(kmh):
    assert ftms.speed_units(kmh) == 65535


@pytest.mark.parametrize("kmh", [1.5, 1.59, 1.0, 0, -1, 2.25, float("nan"), float("inf"), float("-inf"), "5", True, None])
def test_bad_speed(kmh):
    with pytest.raises(ftms.LimitError):
        ftms.speed_units(kmh)


def test_a_speed_between_steps_is_refused():
    with pytest.raises(ftms.LimitError, match=r"in steps of 0\.1 km/h, not 2\.25"):
        ftms.speed_units(2.25)


@pytest.mark.parametrize("cap", [10.1, 1.6, 1.69, 1.0, -3, float("nan"), float("inf"), "5", True, None])
def test_bad_cap(cap):
    with pytest.raises(ftms.LimitError):
        ftms.cap_units(cap)


def test_cap_between_steps_rounds_down():
    assert ftms.cap_units(5.55) == 550


def test_the_lowest_limits():
    assert ftms.speed_units(1.6) == 160 and ftms.cap_units(1.7) == 170
    for refuse, value in ((ftms.speed_units, 1.5), (ftms.cap_units, 1.6)):
        with pytest.raises(ftms.LimitError, match=r"the slowest speed is 1\.6 km/h \(1 mile per hour\)"):
            refuse(value)
    with pytest.raises(ftms.LimitError, match=r"1 mile per hour is slightly more than 1\.6 km/h"):
        ftms.cap_units(1.6)


@pytest.mark.parametrize("hold", [-1, float("nan"), float("inf")])
def test_bad_hold(hold):
    with pytest.raises(ftms.LimitError):
        ftms.check_hold(hold)


def test_idle_capture():
    frames = re.findall(r"^\S+  (2acd|2ad3)  ([0-9a-f ]+)$", CAPTURE.read_text(), re.M)
    assert {c for c, _ in frames} == {"2acd", "2ad3"}
    monitor = ftms.Monitor()
    for channel, raw in frames:
        assert monitor.feed(channel, h(raw)) is not None
    assert monitor.readings() == {"speed_kmh": 0, "distance_m": 0, "elapsed_s": 0, "state": "idle"}


def test_moving_frame():
    # 2.30 mph, 66051 m, energy and heart rate set to noise, 300 s
    frame = ftms.read_treadmill_data(h("84 05 e6 00 03 02 01 aa aa bb bb cc dd 2c 01"))
    assert frame == ftms.TreadmillData(pytest.approx(2.3 * 1.609344), 66051, 300)


def test_fields_follow_the_flags():
    assert ftms.read_treadmill_data(h("00 00 64 00")) == ftms.TreadmillData(speed_kmh=1.609344)
    assert ftms.read_treadmill_data(h("01 04 05 00")) == ftms.TreadmillData(elapsed_s=5)


@pytest.mark.parametrize(
    "raw",
    ["", "84", "84 05", "84 05" + " 00" * 12, "84 05" + " 00" * 14, "02 00 64 00", "00 20 64 00"],
)
def test_short_long_or_unknown_flags(raw):
    assert ftms.Monitor().feed("2acd", h(raw)) is None


@pytest.mark.parametrize(
    "channel, raw, state",
    [
        ("2ad3", "00 01", "idle"),
        ("2ad3", "00 0d", "running"),
        ("2ad3", "00 0e", "pre-workout"),
        ("2ad3", "00 0f", "stopping"),
        ("2ada", "02 01", "stopping"),
        ("2ada", "02 02", "paused"),
        ("2ada", "03", "stopped by the safety key"),
        ("2ada", "04", "running"),
        ("2ada", "ff", "control lost"),
    ],
)
def test_states(channel, raw, state):
    monitor = ftms.Monitor()
    assert state in monitor.feed(channel, h(raw))
    assert monitor.state == state


def test_the_speed_is_named_as_the_one_it_is_set_to():
    assert ftms.Monitor().feed("2acd", h("00 00 64 00")) == "set to 1.6 km/h"


def test_target_speed_changed():
    assert ftms.Monitor().feed("2ada", h("05 64 00")) == "now set to 1.6 km/h"
    assert ftms.Monitor().feed("2ada", h("05 2c 01")) == "now set to 4.8 km/h"


@pytest.mark.parametrize("channel, raw", [("2ad3", "00"), ("2ad3", "00 63"), ("2ada", "05 01"), ("2ada", ""), ("fff1", "00 01")])
def test_unknown_state_frames_change_nothing(channel, raw):
    monitor = ftms.Monitor()
    assert monitor.feed(channel, h(raw)) is None
    assert monitor.state == "unknown"


def test_channels_must_be_inside_the_ftms_service_with_the_right_properties():
    data = Char(full_uuid("2acd"), ("notify",), 8)
    found, missing = ftms.find_channels([Service(full_uuid("1826"), (data,))])
    assert found == {"2acd": data} and missing == []

    _, missing = ftms.find_channels([Service(full_uuid("fff0"), (data,))])
    assert len(missing) == 2 and "1826" in missing[0]
    _, missing = ftms.find_channels([Service(full_uuid("1826"), (Char(full_uuid("2acd"), ("read",)),))])
    assert len(missing) == 1 and "2acd" in missing[0]
