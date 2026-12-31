"""FitShow frames, states and the speed unit, against literals from fitshow-bytes.md."""

from decimal import Decimal

import pytest

from treadmill import fitshow
from treadmill.fitshow import MPH


def h(text):
    return bytes.fromhex(text)


def test_commands_and_questions_are_byte_exact():
    assert fitshow.STATUS_QUESTION == h("02 51 51 03")
    assert fitshow.RANGE_QUESTION == h("02 50 02 52 03")
    assert fitshow.START == h("02 53 01 00 00 00 00 00 00 00 00 52 03")
    assert fitshow.STOP == h("02 53 03 50 03")
    assert fitshow.PAUSE == h("02 53 06 55 03")
    assert fitshow.target_speed(20) == h("02 53 02 14 00 45 03")
    assert fitshow.target_speed(12) == h("02 53 02 0c 00 5d 03")


def test_no_command_is_a_question():
    for command in (fitshow.START, fitshow.STOP, fitshow.PAUSE, fitshow.target_speed(10)):
        assert command not in fitshow.QUESTIONS


def test_target_steps():
    assert fitshow.target_steps(h("02 53 02 14 00 45 03")) == 20
    for other in ("", "02 53 02 14 00 44 03", "02 53 02 14 01 44 03", "02 53 03 50 03", "02 64 00", "02 53 02 14 45 03"):
        assert fitshow.target_steps(h(other)) is None


@pytest.mark.parametrize(
    "payload, words",
    [("51 00", "idle"), ("51 01", "ended"), ("51 02 03", "start countdown, 3 s left"), ("51 02", "start countdown"),
     ("51 03 0a 00", "running"), ("51 04", "stopping"), ("51 05", "error"), ("51 06", "stopped by the safety key"),
     ("51 0a", "paused"), ("51 63", "unknown state 63")],
)
def test_states(payload, words):
    assert str(fitshow.read_state(fitshow.encode_frame(h(payload)))) == words


@pytest.mark.parametrize("raw", ["", "02 51 00 50 03", "02 51 51 03", "02 50 00 50 03"])
def test_not_a_state(raw):
    assert fitshow.read_state(h(raw)) is None


def test_only_the_known_range_answer_has_a_unit():
    speeds = fitshow.read_range(h("02 50 02 64 0a 00 3c 03"))
    assert (speeds.highest, speeds.lowest, speeds.unit_byte, speeds.unit) == (100, 10, 0, MPH)
    others = [(n, 10, 0) for n in range(256) if n != 100]
    others += [(100, n, 0) for n in range(256) if n != 10]
    others += [(100, 10, n) for n in range(1, 256)]
    others += [(62, 6, 1), (62, 6, 0), (95, 8, 0), (0, 0, 0)]
    for numbers in others:
        speeds = fitshow.read_range(fitshow.encode_frame(bytes([0x50, 0x02, *numbers])))
        assert (speeds.highest, speeds.lowest, speeds.unit_byte) == numbers and speeds.unit is None


@pytest.mark.parametrize("raw", ["02 50 02 52 03", "02 50 02 64 0a 36 03", "02 50 02 64 0a 00 00 3c 03",
                                 "02 50 02 64 0a 00 3d 03", "02 50 03 64 0a 00 3d 03", ""])
def test_malformed_ranges(raw):
    assert fitshow.read_range(h(raw)) is None


def test_conversion():
    assert MPH.name == "mph" and MPH.lowest == 10
    assert MPH.kmh(10) == Decimal("1.609344") and MPH.kmh(15) == Decimal("2.414016")
    assert [MPH.nearest_steps(Decimal(x)) for x in ("1.6", "2.0", "2.5", "10", "655.35")] == [10, 12, 16, 62, 255]
    assert [MPH.steps_within(Decimal(x)) for x in ("1.7", "2.5", "10")] == [10, 15, 62]
