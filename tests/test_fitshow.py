"""FitShow frames, states and the speed unit, against literals from fitshow-bytes.md."""

from decimal import Decimal

import pytest

from treadmill import fitshow
from treadmill.fitshow import KMH, MPH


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


@pytest.mark.parametrize(
    "highest, lowest, unit",
    [(100, 10, KMH), (95, 8, KMH), (105, 12, KMH), (62, 6, MPH), (60, 5, MPH), (64, 7, MPH),
     (94, 10, None), (106, 10, None), (100, 7, None), (100, 13, None), (59, 6, None), (65, 6, None), (62, 4, None),
     (62, 8, None), (100, 6, None), (62, 10, None), (80, 5, None), (0, 0, None)],
)
@pytest.mark.parametrize("unit_byte", [0, 1, 0xFF])  # shown, not used
def test_the_unit_comes_from_the_two_numbers(highest, lowest, unit, unit_byte):
    speeds = fitshow.read_range(fitshow.encode_frame(bytes([0x50, 0x02, highest, lowest, unit_byte])))
    assert (speeds.highest, speeds.lowest, speeds.unit_byte, speeds.unit) == (highest, lowest, unit_byte, unit)


@pytest.mark.parametrize("raw", ["02 50 02 52 03", "02 50 02 64 0a 36 03", "02 50 02 64 0a 00 00 3c 03",
                                 "02 50 02 64 0a 00 3d 03", "02 50 03 64 0a 00 3d 03", ""])
def test_malformed_ranges(raw):
    assert fitshow.read_range(h(raw)) is None


def test_conversion():
    assert KMH.kmh(23) == Decimal("2.3") and MPH.kmh(15) == Decimal("2.414016")
    assert [KMH.nearest_steps(Decimal(x)) for x in ("1.0", "2.3", "655.35")] == [10, 23, 255]
    assert [MPH.nearest_steps(Decimal(x)) for x in ("1.0", "2.0", "2.5", "655.35")] == [6, 12, 16, 255]
    assert KMH.steps_within(Decimal("2.5")) == 25 and MPH.steps_within(Decimal("2.5")) == 15
