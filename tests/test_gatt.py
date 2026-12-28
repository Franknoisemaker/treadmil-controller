from datetime import datetime

import pytest

from treadmill.cli import format_frame
from treadmill.gatt import (
    ChannelError,
    Char,
    Service,
    describe_value,
    format_layout,
    full_uuid,
    pick_channels,
    readable_chars,
    short_uuid,
    subscribable_chars,
)

FFE1 = full_uuid("ffe1")
FFE4 = full_uuid("ffe4")
FFF1 = full_uuid("fff1")
FFF2 = full_uuid("fff2")
AE01 = full_uuid("ae01")
OTHER = full_uuid("2a00")


def test_full_uuid():
    assert full_uuid("FFE1") == "0000ffe1-0000-1000-8000-00805f9b34fb"


def test_layout_lists_every_service_and_char_with_properties():
    services = [
        Service(full_uuid("ffe0"), (Char(FFE1, ("write-without-response", "write")), Char(FFE4, ("notify",)))),
        Service(full_uuid("1814"), ()),
    ]
    assert format_layout(services).splitlines() == [
        f"service {full_uuid('ffe0')}",
        f"  char {FFE1}  [write-without-response, write]",
        f"  char {FFE4}  [notify]",
        f"service {full_uuid('1814')}",
    ]


def test_unique_candidates_are_picked_automatically():
    chars = [Char(FFE1, ("write",)), Char(FFE4, ("notify",)), Char(OTHER, ("read",))]
    channels, notes = pick_channels(chars)
    assert (channels.write, channels.notify, channels.source) == (FFE1, FFE4, "auto")
    assert notes == []


def test_uppercase_uuids_from_device_still_match():
    chars = [Char(FFE1.upper(), ("write-without-response",)), Char(FFE4.upper(), ("notify",))]
    channels, _ = pick_channels(chars)
    assert (channels.write, channels.notify) == (FFE1, FFE4)


def test_known_uuid_without_needed_property_is_not_a_candidate():
    chars = [Char(FFE1, ("read",)), Char(FFE4, ("notify",))]
    with pytest.raises(ChannelError, match="none of the known write"):
        pick_channels(chars)


def test_ambiguous_without_config_exits_with_message():
    chars = [Char(FFE1, ("write",)), Char(FFF2, ("write",)), Char(FFE4, ("notify",))]
    with pytest.raises(ChannelError) as e:
        pick_channels(chars)
    assert "several" in str(e.value) and "config.toml" in str(e.value)


def test_none_found_without_config_exits_with_message():
    with pytest.raises(ChannelError, match="none of the known notify"):
        pick_channels([Char(OTHER, ("read", "notify"))])


def test_ambiguous_uses_config():
    chars = [Char(FFE1, ("write",)), Char(AE01, ("write",)), Char(FFE4, ("notify",)), Char(FFF1, ("notify",))]
    channels, notes = pick_channels(chars, AE01.upper(), FFF1)
    assert (channels.write, channels.notify, channels.source) == (AE01, FFF1, "config")
    assert any("several" in n for n in notes) and notes[-1] == "using write/notify UUIDs from config"


def test_config_uuid_missing_on_device_is_rejected():
    chars = [Char(FFE1, ("write",)), Char(FFF2, ("write",)), Char(FFE4, ("notify",))]
    with pytest.raises(ChannelError, match="notify_uuid .* is not a notify"):
        pick_channels(chars, FFE1, FFF1)


def test_format_frame_is_timestamped_hex():
    ts = datetime(2026, 12, 1, 9, 5, 7, 123456)
    assert format_frame(ts, bytes([0x02, 0x51, 0x03, 0x52, 0x03])) == "09:05:07.123  02 51 03 52 03"


def test_duplicate_uuid_counts_as_ambiguous():
    chars = [Char(FFE1, ("write",)), Char(FFE4, ("notify",)), Char(FFE4, ("notify",))]
    with pytest.raises(ChannelError, match="several"):
        pick_channels(chars)


def test_duplicate_config_uuid_is_rejected():
    chars = [Char(FFE1, ("write",)), Char(FFE4, ("notify",)), Char(FFE4, ("notify",))]
    with pytest.raises(ChannelError, match="appears 2 times"):
        pick_channels(chars, FFE1, FFE4)


def test_short_form_config_uuids_are_accepted():
    chars = [Char(FFE1, ("write",)), Char(FFF2, ("write",)), Char(FFE4, ("notify",))]
    channels, _ = pick_channels(chars, "FFF2", " ffe4 ")
    assert (channels.write, channels.notify) == (FFF2, FFE4)


def test_short_uuid():
    assert short_uuid(FFE1.upper()) == "ffe1"
    assert short_uuid("d18d2c10-c44c-11e8-a355-529269fb1459") == "d18d2c10-c44c-11e8-a355-529269fb1459"


def test_readable_and_subscribable_chars():
    chars = [Char(FFE1, ("read",)), Char(FFE4, ("notify",)), Char(FFF2, ("write", "indicate")), Char(AE01, ("write",))]
    assert readable_chars(chars) == [chars[0]]
    assert subscribable_chars(chars) == [chars[1], chars[2]]


@pytest.mark.parametrize(
    "uuid, data, expected",
    [
        (full_uuid("2a29"), b"FitShow\x00", "46 69 74 53 68 6f 77 00  (manufacturer: 'FitShow')"),
        (full_uuid("2ad4"), bytes([0x64, 0, 0xB0, 0x04, 0x0A, 0]), "64 00 b0 04 0a 00  (speed 1-12 km/h, step 0.1)"),
        (full_uuid("2ad5"), bytes([0, 0, 0x78, 0, 0x0A, 0]), "00 00 78 00 0a 00  (incline 0-12 %, step 1)"),
        (full_uuid("2ad4"), b"\x01", "01"),  # too short to decode: raw only
        (full_uuid("fff3"), b"ok", "6f 6b  ('ok')"),
        (full_uuid("fff3"), b"\x01\xff", "01 ff"),
        (full_uuid("fff3"), b"", "(empty)"),
    ],
)
def test_describe_value(uuid, data, expected):
    assert describe_value(uuid, data) == expected


def test_format_frame_with_channel_tag():
    ts = datetime(2026, 12, 1, 9, 5, 7, 123456)
    assert format_frame(ts, b"\x02\x03", "fff1") == "09:05:07.123  fff1  02 03"
