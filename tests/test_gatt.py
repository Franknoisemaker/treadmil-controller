from datetime import datetime

import pytest

from treadmill.cli import format_frame
from treadmill.gatt import ChannelError, Char, Service, format_layout, full_uuid, pick_channels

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
