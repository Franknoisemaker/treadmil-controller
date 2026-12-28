"""Command line: `treadmill scan` and `treadmill listen`.

This story only listens: nothing here writes to a treadmill characteristic.
Reading values and subscribing to notifications ask the device for nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

from treadmill.config import DEFAULT_PATH, Config, ConfigError, load_config
from treadmill.devices import DEFAULT_PREFIXES, Device, format_device_list, is_treadmill_name, scan, select_device
from treadmill.gatt import (
    Char,
    ChannelError,
    Service,
    describe_value,
    format_layout,
    pick_channels,
    readable_chars,
    short_uuid,
    subscribable_chars,
)

NOT_FOUND = "No matching device found."
CLOSE_OTHER_APPS = "Close FitShow, Kinomap and any other app using the treadmill's Bluetooth first."


def format_frame(ts: datetime, data: bytes, channel: str | None = None) -> str:
    """`HH:MM:SS.mmm  fff1  02 51 03 ...` — raw, unparsed."""
    stamp = f"{ts:%H:%M:%S.%f}"[:-3]
    return f"{stamp}  {channel}  {data.hex(' ')}" if channel else f"{stamp}  {data.hex(' ')}"


def choose_device(
    devices: list[Device],
    index: int | None,
    name: str | None,
    ask: Callable[[str], str] = input,
    prefixes: tuple[str, ...] = DEFAULT_PREFIXES,
) -> Device | None:
    """Pick by --index / --name, else prompt for an index when a likely treadmill was seen."""
    if index is not None or name is not None:
        return select_device(devices, index=index, name=name)
    if not any(is_treadmill_name(d.name, prefixes) for d in devices):
        return None
    try:
        answer = ask("Device index: ").strip()
    except EOFError:
        return None
    if not answer.isdigit():
        return None
    return select_device(devices, index=int(answer))


def _prefixes(config: Config) -> tuple[str, ...]:
    return config.name_prefixes or DEFAULT_PREFIXES


def _print_scan(devices: list[Device], prefixes: tuple[str, ...]) -> None:
    if devices:
        print(format_device_list(devices, prefixes))
        print(f"(* = likely treadmill, name starts with {', '.join(prefixes)})")


def _load(path: Path) -> Config | None:
    """Config for this run, or None after printing why it can't be used."""
    if path != DEFAULT_PATH and not path.exists():
        print(f"Config file not found: {path}")
        return None
    try:
        return load_config(path)
    except ConfigError as e:
        print(e)
        return None


def cmd_scan(args: argparse.Namespace) -> int:
    config = _load(args.config)
    if config is None:
        return 1
    prefixes = _prefixes(config)
    print(CLOSE_OTHER_APPS)
    devices = asyncio.run(scan(args.timeout, prefixes))
    _print_scan(devices, prefixes)
    if not any(is_treadmill_name(d.name, prefixes) for d in devices):
        print(NOT_FOUND + " (no likely treadmill seen; is it on?)")
        return 1
    return 0


async def _listen(device: Device, config: Config) -> int:
    from bleak import BleakClient

    print(f"Connecting to {device.name} ({device.address}) ...")
    async with BleakClient(device.address) as client:
        services = [
            Service(
                uuid=s.uuid,
                chars=tuple(
                    Char(uuid=c.uuid, properties=tuple(c.properties), handle=c.handle)
                    for c in s.characteristics
                ),
            )
            for s in client.services
        ]
        print("GATT layout:")
        print(format_layout(services))

        chars = [c for s in services for c in s.chars]
        try:
            channels, notes = pick_channels(chars, config.write_uuid, config.notify_uuid)
        except ChannelError as e:
            print(f"Cannot choose channels: {e}")
            return 1
        for note in notes:
            print(note)
        print(f"write channel:  {channels.write} ({channels.source})")
        print(f"notify channel: {channels.notify} ({channels.source})")

        print("Readable values:")
        for c in readable_chars(chars):
            try:
                data = bytes(await client.read_gatt_char(c.handle))
            except Exception as e:
                print(f"  {short_uuid(c.uuid)}  read failed: {type(e).__name__}: {e}")
            else:
                print(f"  {short_uuid(c.uuid)}  {describe_value(c.uuid, data)}")

        subscribed: list[Char] = []
        for c in subscribable_chars(chars):
            tag = short_uuid(c.uuid)

            def on_notify(_sender, data: bytearray, tag: str = tag) -> None:
                print(format_frame(datetime.now(), bytes(data), tag), flush=True)

            try:
                await client.start_notify(c.handle, on_notify)
            except Exception as e:
                print(f"could not subscribe to {tag}: {type(e).__name__}: {e}")
            else:
                subscribed.append(c)
        if not subscribed:
            print("Could not subscribe to any channel.")
            return 1

        print(f"Listening on {', '.join(short_uuid(c.uuid) for c in subscribed)}; press Ctrl-C to stop.")
        try:
            await asyncio.Event().wait()
        finally:
            for c in subscribed:
                if not client.is_connected:
                    break
                try:
                    await client.stop_notify(c.handle)
                except Exception:
                    pass
    return 0


def cmd_listen(args: argparse.Namespace) -> int:
    config = _load(args.config)
    if config is None:
        return 1
    prefixes = _prefixes(config)
    print(CLOSE_OTHER_APPS)
    devices = asyncio.run(scan(args.timeout, prefixes))
    _print_scan(devices, prefixes)  # always, so --index can be checked against this scan's rows
    device = choose_device(devices, args.index, args.name, prefixes=prefixes)
    if device is None:
        print(NOT_FOUND)
        return 1
    try:
        return asyncio.run(_listen(device, config))
    except KeyboardInterrupt:
        print("Stopped.")
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="treadmill", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--config", type=Path, default=DEFAULT_PATH, help="config file (default config.toml)")
        p.add_argument("--timeout", type=float, default=5.0, help="scan seconds (default 5)")

    p_scan = sub.add_parser("scan", help="list nearby BLE devices, flagging likely treadmills")
    common(p_scan)
    p_scan.set_defaults(func=cmd_scan)

    p_listen = sub.add_parser("listen", help="connect, read its values and print every raw frame")
    pick = p_listen.add_mutually_exclusive_group()
    pick.add_argument("--index", type=int, help="pick by index in the list this scan prints")
    pick.add_argument("--name", help="pick by exact name, e.g. LJJ-071B9F")
    common(p_listen)
    p_listen.set_defaults(func=cmd_listen)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("Stopped.")
        return 0
    except Exception as e:  # Bluetooth errors: report, don't dump a traceback
        print(f"Error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
