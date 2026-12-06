"""Command line: `treadmill scan` and `treadmill listen`.

This story only listens: nothing here writes to a treadmill characteristic.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable

from treadmill.config import DEFAULT_PATH, ConfigError, load_config
from treadmill.devices import Device, format_device_list, is_treadmill_name, scan, select_device
from treadmill.gatt import Char, ChannelError, Service, format_layout, pick_channels

NOT_FOUND = "No matching device found."
CLOSE_OTHER_APPS = "Close FitShow, Kinomap and any other app using the treadmill's Bluetooth first."


def format_frame(ts: datetime, data: bytes) -> str:
    """`HH:MM:SS.mmm  02 51 03 ...` — raw, unparsed."""
    return f"{ts:%H:%M:%S.%f}"[:-3] + "  " + data.hex(" ")


def choose_device(
    devices: list[Device],
    index: int | None,
    name: str | None,
    ask: Callable[[str], str] = input,
) -> Device | None:
    """Pick by --index / --name, else prompt for an index when an FS- device was seen."""
    if index is not None or name is not None:
        return select_device(devices, index=index, name=name)
    if not any(is_treadmill_name(d.name) for d in devices):
        return None
    try:
        answer = ask("Device index: ").strip()
    except EOFError:
        return None
    if not answer.isdigit():
        return None
    return select_device(devices, index=int(answer))


def _print_scan(devices: list[Device]) -> None:
    if devices:
        print(format_device_list(devices))
        print("(* = FitShow treadmill, name starts with FS-)")


def cmd_scan(args: argparse.Namespace) -> int:
    print(CLOSE_OTHER_APPS)
    devices = asyncio.run(scan(args.timeout))
    if not any(is_treadmill_name(d.name) for d in devices):
        _print_scan(devices)
        print(NOT_FOUND + " (no FS- device seen; is the treadmill on?)")
        return 1
    _print_scan(devices)
    return 0


async def _listen(device: Device, config_path: Path) -> int:
    from bleak import BleakClient

    try:
        config = load_config(config_path)
    except ConfigError as e:
        print(e)
        return 1

    print(f"Connecting to {device.name} ({device.address}) ...")
    async with BleakClient(device.address) as client:
        services = [
            Service(
                uuid=s.uuid,
                chars=tuple(Char(uuid=c.uuid, properties=tuple(c.properties)) for c in s.characteristics),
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

        def on_notify(_sender, data: bytearray) -> None:
            print(format_frame(datetime.now(), bytes(data)), flush=True)

        await client.start_notify(channels.notify, on_notify)
        print("Listening; press Ctrl-C to stop.")
        try:
            await asyncio.Event().wait()
        finally:
            if client.is_connected:
                try:
                    await client.stop_notify(channels.notify)
                except Exception:
                    pass
    return 0


def cmd_listen(args: argparse.Namespace) -> int:
    print(CLOSE_OTHER_APPS)
    if args.config != DEFAULT_PATH and not args.config.exists():
        print(f"Config file not found: {args.config}")
        return 1
    devices = asyncio.run(scan(args.timeout))
    _print_scan(devices)  # always, so --index can be checked against this scan's rows
    device = choose_device(devices, args.index, args.name)
    if device is None:
        print(NOT_FOUND)
        return 1
    try:
        return asyncio.run(_listen(device, args.config))
    except KeyboardInterrupt:
        print("Stopped.")
        return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="treadmill", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="list nearby BLE devices, flagging FS- treadmills")
    p_scan.add_argument("--timeout", type=float, default=5.0, help="scan seconds (default 5)")
    p_scan.set_defaults(func=cmd_scan)

    p_listen = sub.add_parser("listen", help="connect to a device and print its raw frames")
    pick = p_listen.add_mutually_exclusive_group()
    pick.add_argument("--index", type=int, help="pick by index in the list this scan prints")
    pick.add_argument("--name", help="pick by exact name, e.g. FS-9f1b07")
    p_listen.add_argument("--config", type=Path, default=DEFAULT_PATH, help="config file (default config.toml)")
    p_listen.add_argument("--timeout", type=float, default=5.0, help="scan seconds (default 5)")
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
