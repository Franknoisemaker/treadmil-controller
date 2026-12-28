"""Command bytes, limits and frame reading, against literals from ftms-bytes.md."""

import re
from pathlib import Path

import pytest

from treadmill import ftms
from treadmill.gatt import Char, Service, full_uuid

CAPTURE = Path(__file__).parent.parent / "docs/hardware/captures/2026-12-27-idle-listen.txt"


def h(text):
    return bytes.fromhex(text)


def test_command_bytes():
    assert ftms.TAKE_CONTROL == h("00")
    assert ftms.START == h("07")
    assert ftms.STOP == h("08 01")
    assert ftms.PAUSE == h("08 02")
    assert ftms.target_speed(ftms.speed_units(1.0)) == h("02 64 00")
    assert ftms.target_speed(ftms.speed_units(10.0)) == h("02 e8 03")


def test_every_tenth_converts_exactly():
    for tenths in range(10, 101):
        assert ftms.speed_units(tenths / 10) == tenths * 10  # 2.3 * 100 as a float gives 229.99...


@pytest.mark.parametrize("kmh", [655.35, 1000, 1e300, 10**400])
def test_absurd_speed_is_still_encodable(kmh):
    assert ftms.speed_units(kmh) == 65535


@pytest.mark.parametrize("kmh", [0.9, 0, -1, 1.25, float("nan"), float("inf"), float("-inf"), "5", True, None])
def test_bad_speed(kmh):
    with pytest.raises(ftms.LimitError):
        ftms.speed_units(kmh)


@pytest.mark.parametrize("cap", [10.1, 0.9, float("nan"), float("inf"), "5", True, None])
def test_bad_cap(cap):
    with pytest.raises(ftms.LimitError):
        ftms.cap_units(cap)


def test_cap_between_steps_rounds_down():
    assert ftms.cap_units(5.55) == 550


@pytest.mark.parametrize("hold", [-1, float("nan"), float("inf")])
def test_bad_hold(hold):
    with pytest.raises(ftms.LimitError):
        ftms.check_hold(hold)


def test_only_five_commands_have_names():
    assert [ftms.command_name(h(x)) for x in ("00", "07", "02 64 00", "08 01", "08 02")] == [
        "take control", "start", "set speed 1 km/h", "stop", "pause",
    ]
    for other in ("", "01", "02", "02 64", "03 0a 00", "08", "08 03", "07 00", "02 64 00 00"):
        assert ftms.command_name(h(other)) is None


@pytest.mark.parametrize(
    "raw, accepted, meaning",
    [
        ("80 00 01", True, "accepted"),
        ("80 00 02", False, "command not supported"),
        ("80 00 03", False, "invalid parameter"),
        ("80 00 04", False, "operation failed"),
        ("80 00 05", False, "control not permitted"),
        ("80 00 09", False, "unknown result 09"),
    ],
)
def test_answers(raw, accepted, meaning):
    answer = ftms.read_answer(h(raw))
    assert (answer.code, answer.accepted, answer.meaning) == (0, accepted, meaning)


@pytest.mark.parametrize("raw", ["", "80", "80 00", "81 00 01", "80 00 01 00"])
def test_not_an_answer(raw):
    assert ftms.read_answer(h(raw)) is None


def test_idle_capture():
    frames = re.findall(r"^\S+  (2acd|2ad3)  ([0-9a-f ]+)$", CAPTURE.read_text(), re.M)
    assert {c for c, _ in frames} == {"2acd", "2ad3"}
    monitor = ftms.Monitor()
    for channel, raw in frames:
        assert monitor.feed(channel, h(raw)) is not None
    assert monitor.readings() == {"speed_kmh": 0, "distance_m": 0, "elapsed_s": 0, "state": "idle"}


def test_moving_frame():
    # 2.30 km/h, 66051 m, energy and heart rate set to noise, 300 s
    frame = ftms.read_treadmill_data(h("84 05 e6 00 03 02 01 aa aa bb bb cc dd 2c 01"))
    assert frame == ftms.TreadmillData(2.3, 66051, 300)


def test_fields_follow_the_flags():
    assert ftms.read_treadmill_data(h("00 00 64 00")) == ftms.TreadmillData(speed_kmh=1.0)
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
        ("2ada", "02 01", "stopped"),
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


def test_target_speed_changed():
    assert "2.5 km/h" in ftms.Monitor().feed("2ada", h("05 fa 00"))


@pytest.mark.parametrize("channel, raw", [("2ad3", "00"), ("2ad3", "00 63"), ("2ada", "05 01"), ("2ada", ""), ("fff1", "00 01")])
def test_unknown_state_frames_change_nothing(channel, raw):
    monitor = ftms.Monitor()
    assert monitor.feed(channel, h(raw)) is None
    assert monitor.state == "unknown"


def test_channels_must_be_inside_the_ftms_service_with_the_right_properties():
    control = Char(full_uuid("2ad9"), ("write", "indicate"), 7)
    data = Char(full_uuid("2acd"), ("notify",), 8)
    found, missing = ftms.find_channels([Service(full_uuid("1826"), (control, data))])
    assert found == {"2ad9": control, "2acd": data} and missing == []

    _, missing = ftms.find_channels([Service(full_uuid("fff0"), (control, data))])
    assert len(missing) == 3 and "1826" in missing[0]
    _, missing = ftms.find_channels(
        [Service(full_uuid("1826"), (Char(full_uuid("2ad9"), ("write",)), Char(full_uuid("2acd"), ("read",))))]
    )
    assert ["2ad9" in missing[0], "2acd" in missing[1]] == [True, True]
