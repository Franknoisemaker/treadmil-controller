"""Command line: `treadmill scan`, `listen`, `run`, `window`, `belt-test` and `fitshow-status`.

`scan` and `listen` never write to a treadmill characteristic: reading values
and subscribing to notifications ask the device for nothing. `run` and
`belt-test` send commands, to a simulated treadmill unless `--real` is given and
confirmed; they all go through `control.Controller`. `window` is a `run` in a window, where
the real treadmill is also picked and confirmed. `fitshow-status` can send two questions and
no command, to a simulated treadmill unless `--real` is given and confirmed.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Callable

from treadmill import belt_test, fitshow, ftms, panel, status_check, terminal
from treadmill.ble import BleakLink, BleakStatusLink
from treadmill.config import DEFAULT_PATH, Config, ConfigError, load_config, load_speed_cap, load_workout_settings
from treadmill.devices import DEFAULT_PREFIXES, Device, format_device_list, is_treadmill_name, scan, select_device
from treadmill.gatt import (
    Char,
    ChannelError,
    describe_value,
    format_layout,
    pick_channels,
    read_services,
    readable_chars,
    short_uuid,
    subscribable_chars,
)
from treadmill.simulator import NEVER, SimulatedFitShow, SimulatedTreadmill

NOT_FOUND = "No matching device found."
CLOSE_OTHER_APPS = "Close FitShow, Kinomap and any other app using the treadmill's Bluetooth first."
SIMULATED_OR_REAL = "--simulate picks a simulated treadmill, so it cannot be used with --real. Nothing was sent."
NEEDS_A_PERSON = "--real needs a person at an interactive terminal. Nothing was sent."
CONFIRMATION = "the belt may move"
_CONDITIONS = """\
THIS WILL MOVE THE REAL BELT. Go on only if all of this is true:
  - You are standing beside the belt, not on it, and nobody else is on it.
  - The power plug is within arm's reach. It is the only physical stop. It has stopped
    the moving belt before.
  - {speed}
Know this before you go on:
  - The app cannot notice a belt that runs too fast. The speed it shows is only the
    one the treadmill says it is set to. The belt's real speed was measured only at
    its slowest, {slowest} km/h.
  - If Bluetooth drops, the belt runs on, and only the plug stops it{reconnect}.
  - Stop during the start countdown has never been tried on this treadmill. No
    official document says what the commands do, so Stop may not work.
{stop} asks for Stop at any time. If the belt does not stop, or moves when it should
not, pull the plug. {plug}"""
SAFETY_CONDITIONS = _CONDITIONS.format(
    slowest=ftms.MIN_KMH,
    stop="Ctrl-C",
    reconnect="",
    plug="That also ends the app.",
    speed=f"The speed is {ftms.MIN_KMH} km/h, unless Stop from this app has already worked once.",
)
LONG_SAFETY_CONDITIONS = _CONDITIONS.format(
    slowest=ftms.MIN_KMH,
    stop="Ctrl-C",
    reconnect="",
    plug="That also ends the app.",
    speed=f"You ran the short belt test first, at {ftms.MIN_KMH} km/h, and its Stop worked.",
)
RUN_SAFETY_CONDITIONS = _CONDITIONS.format(
    slowest=ftms.MIN_KMH,
    stop="Space or Ctrl-C",
    reconnect=",\n    unless the app can connect again. It tries only when you press r",
    plug="That also drops the\nconnection; Ctrl-C then leaves the app.",
    speed=f"You ran the short belt test first, at {ftms.MIN_KMH} km/h, and its Stop worked.",
)
STATUS_CONFIRMATION = "the belt is clear"
STATUS_CONDITIONS = f"""\
This sends the REAL treadmill two questions, each up to {status_check.TRIES} times:
  {fitshow.STATUS_QUESTION.hex(" ")} ("what is your status?")
  {fitshow.RANGE_QUESTION.hex(" ")} ("what is your speed range?")
They are not movement commands, and this treadmill has answered both before.
Go on only if all of this is true:
  - Nobody is on the belt, and you are standing beside it.
  - The power plug is within arm's reach. It is the only way to stop the belt:
    this check cannot stop it.
If the belt moves, pull the plug."""
DEFAULT_SPEED, DEFAULT_HOLD = ftms.MIN_KMH, 20.0
# As the real treadmill did on 2026-12-30.
LIKE_REAL = {
    "as_real": True, "countdown": 3, "reports_set_speed": True, "stopping": 1, "restarts_on_repeat": True,
}
# What --simulate can make the simulated treadmill do, and how.
SIMULATED = {
    None: {},
    "countdown": {"countdown": 5},
    "ignores-speed": {"ignores_speed": True},
    "unclear-unit": {"range_answer": b"\x50\x02\x50\x05\x00"},
    "no-unit": {"range_answer": None},
    "too-fast": {"speed_factor": 1.6},
    # As the real treadmill did on 2026-12-30.
    "stop-restarts": {"countdown": 3, "reports_set_speed": True, "stopping": 2, "restarts_on_repeat": True},
    # As it did on 2026-12-31: it accepts Stop, but never says that the belt has stopped.
    "stays-stopping": {**LIKE_REAL, "stopping": NEVER},
    # The connection drops once while the belt runs, and the first attempt to reconnect fails.
    "link-drops": {**LIKE_REAL, "drops_after": 10, "refuses_after_drop": 1},
}
# With a factor, the speed must not simply be reported as the one it was set to.
_NOT_FOR_TOO_FAST = {"reports_set_speed": False}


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
        services = read_services(client.services)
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


def _at_a_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _confirm_real(conditions: str, details: list[str], device: Device) -> bool:
    """Show the safety conditions (epic C5) and wait for the exact text."""
    print()
    print(conditions)
    print(f"Treadmill: {device.name or '(no name)'} ({device.address}).")
    for line in details:
        print(line)
    return input(f'Type "{CONFIRMATION}" to go on: ') == CONFIRMATION


def _belt_test_details(speed: float, hold: float, cap: float, long: bool) -> list[str]:
    cap_units = ftms.cap_units(cap)
    # The step that will be sent, as the write point works it out; not simply the lower of the two.
    asked, highest = Decimal(ftms.speed_units(speed)) / 100, Decimal(cap_units) / 100
    sent = fitshow.MPH.kmh(min(fitshow.MPH.nearest_steps(asked), fitshow.MPH.steps_within(highest)))
    if long:
        return [
            f"The highest speed this test asks for is {sent:.1f} km/h; the cap is {cap_units / 100:g} km/h.",
            f"It changes speed by itself, every {hold:g} s. Stay off the belt until the test says it is",
            "complete.",
        ]
    return [f"Speed {sent:.1f} km/h for {hold:g} s; the cap is {cap_units / 100:g} km/h."]


def _run_details(cap: float) -> list[str]:
    return [
        f"The belt starts at {ftms.MIN_KMH} km/h. Your keys change the speed, up to the cap of {cap:g} km/h.",
        "This app does not start the belt before you press the start key.",
    ]


def _pick_real(args: argparse.Namespace, config: Config, conditions: str, details: list[str]) -> Device | None:
    """The confirmed device, or None after saying why there is none."""
    if not _at_a_terminal():
        print(NEEDS_A_PERSON)
        return None
    prefixes = _prefixes(config)
    try:
        print(CLOSE_OTHER_APPS)
        devices = asyncio.run(scan(args.timeout, prefixes))
        _print_scan(devices, prefixes)
        device = choose_device(devices, args.index, args.name, prefixes=prefixes)
        if device is None:
            print(NOT_FOUND)
            return None
        if _confirm_real(conditions, details, device):
            return device
    except (EOFError, KeyboardInterrupt):
        print()
    print("Not confirmed. Did not connect; nothing was sent.")
    return None


def cmd_belt_test(args: argparse.Namespace) -> int:
    config = _load(args.config)
    if config is None:
        return 1
    if args.long and (args.speed is not None or args.hold is not None):
        print("--long has its own speeds and hold times, so it takes no --speed or --hold. Nothing was sent.")
        return 1
    if args.real and args.simulate is not None:
        print(SIMULATED_OR_REAL)
        return 1
    if args.long:
        speed, hold = belt_test.LONG_SPEED, belt_test.LONG_HOLD
    else:
        speed = DEFAULT_SPEED if args.speed is None else args.speed
        hold = DEFAULT_HOLD if args.hold is None else args.hold
    try:
        ftms.speed_units(speed)
        ftms.check_hold(hold)
        cap = load_speed_cap(args.config)
    except (ftms.LimitError, ConfigError) as e:
        print(f"{e}. Nothing was sent.")
        return 1
    if not args.real and (args.name is not None or args.index is not None):
        print("--name and --index pick a real treadmill, so they need --real. Nothing was sent.")
        return 1
    if args.real:
        conditions = LONG_SAFETY_CONDITIONS if args.long else SAFETY_CONDITIONS
        device = _pick_real(args, config, conditions, _belt_test_details(speed, hold, cap, args.long))
        if device is None:
            return 1
        link = BleakLink(device.address)
    else:
        link = SimulatedTreadmill(**SIMULATED[args.simulate])
    return belt_test.run(
        link, speed=speed, hold=hold, cap=cap, recordings=args.recordings, long=args.long, simulate=args.simulate
    )


def cmd_run(args: argparse.Namespace) -> int:
    config = _load(args.config)
    if config is None:
        return 1
    if args.real and args.simulate is not None:
        print(SIMULATED_OR_REAL)
        return 1
    if not args.real and (args.name is not None or args.index is not None):
        print("--name and --index pick a real treadmill, so they need --real. Nothing was sent.")
        return 1
    try:
        cap = load_speed_cap(args.config)
    except (ftms.LimitError, ConfigError) as e:
        print(f"{e}. Nothing was sent.")
        return 1
    if not _at_a_terminal():
        print("A run is driven with single keys, so it needs an interactive terminal. Nothing was sent.")
        return 1
    if args.real:
        device = _pick_real(args, config, RUN_SAFETY_CONDITIONS, _run_details(cap))
        if device is None:
            return 1
        link = BleakLink(device.address)
    else:
        link = _simulated_for_a_run(args.simulate)
    return terminal.run(link, cap=cap, recordings=args.recordings, simulate=args.simulate)


def _simulated_for_a_run(simulate: str | None) -> SimulatedTreadmill:
    too_fast = _NOT_FOR_TOO_FAST if simulate == "too-fast" else {}
    return SimulatedTreadmill(**{**LIKE_REAL, **SIMULATED[simulate], **too_fast})


def cmd_window(args: argparse.Namespace) -> int:
    config = _load(args.config)
    if config is None:
        return 1
    if args.real and args.simulate is not None:
        print(SIMULATED_OR_REAL)
        return 1
    try:
        cap = load_speed_cap(args.config)
    except (ftms.LimitError, ConfigError) as e:
        print(f"{e}. Nothing was sent.")
        return 1
    try:
        workouts = load_workout_settings(args.config)
    except ConfigError as e:
        print(f"{e}. Nothing was sent.")
        return 1
    if args.real and not _at_a_terminal():
        print(NEEDS_A_PERSON)
        return 1
    try:
        from treadmill import window  # only here: nothing else needs PySide6
    except ImportError as e:
        print(f"The window needs PySide6, which cannot be loaded: {e}.")
        print("Install it with `uv sync`. The other commands, such as `treadmill run`, work without it.")
        return 1
    treadmill = _real_for_a_window(args, config, cap) if args.real else _simulated_for_a_run(args.simulate)
    return window.run(treadmill, cap=cap, recordings=args.recordings, workouts=workouts, simulate=args.simulate)


def _real_for_a_window(args: argparse.Namespace, config: Config, cap: float) -> panel.RealTreadmill:
    """What `_pick_real` uses, for the window to do the same. Connects to nothing."""
    prefixes = _prefixes(config)
    return panel.RealTreadmill(
        scan=lambda: scan(args.timeout, prefixes),
        scan_time=args.timeout,
        link_to=lambda address: BleakLink(address),
        is_likely=lambda device: is_treadmill_name(device.name, prefixes),
        close_other_apps=CLOSE_OTHER_APPS,
        conditions=RUN_SAFETY_CONDITIONS,
        details=tuple(_run_details(cap)),
        confirmation=CONFIRMATION,
    )


def cmd_fitshow_status(args: argparse.Namespace) -> int:
    config = _load(args.config)
    if config is None:
        return 1
    if not args.real:
        if args.name is not None or args.index is not None:
            print("--name and --index pick a real treadmill, so they need --real. Nothing was sent.")
            return 1
        link = SimulatedFitShow(answer=None, range_answer=None) if args.simulate == "silent" else SimulatedFitShow()
        return status_check.run(link, args.recordings)
    if args.simulate is not None:
        print(SIMULATED_OR_REAL)
        return 1
    if not _at_a_terminal():
        print(NEEDS_A_PERSON)
        return 1
    try:
        print(CLOSE_OTHER_APPS)
        prefixes = _prefixes(config)
        devices = asyncio.run(scan(args.timeout, prefixes))
        _print_scan(devices, prefixes)
        device = choose_device(devices, args.index, args.name, prefixes=prefixes)
        if device is None:
            print(NOT_FOUND)
            return 1
        print()
        print(STATUS_CONDITIONS)
        print(f"Treadmill: {device.name or '(no name)'} ({device.address}).")
        confirmed = input(f'Type "{STATUS_CONFIRMATION}" to go on: ') == STATUS_CONFIRMATION
    except (EOFError, KeyboardInterrupt):
        print()
        confirmed = False
    if not confirmed:
        print("Not confirmed. Did not connect; nothing was sent.")
        return 1
    return status_check.run(BleakStatusLink(device.address), args.recordings)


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

    simulations = [name for name in SIMULATED if name]
    p_run = sub.add_parser("run", help="drive a whole run with single keys, on a simulated treadmill")
    p_run.add_argument(
        "--simulate",
        choices=simulations,
        help="a simulated treadmill that misbehaves; without this, it behaves as the real one did",
    )
    p_run.add_argument("--recordings", type=Path, default=Path("recordings"), help="folder for the recording")
    p_run.add_argument("--real", action="store_true", help="move the REAL belt, after a typed confirmation")
    pick = p_run.add_mutually_exclusive_group()
    pick.add_argument("--index", type=int, help="with --real: pick by index in the list this scan prints")
    pick.add_argument("--name", help="with --real: pick by exact name, e.g. LJJ-071B9F")
    common(p_run)
    p_run.set_defaults(func=cmd_run)

    p_window = sub.add_parser("window", help="drive a run from a window, on a simulated treadmill, or with --real on the real one")
    p_window.add_argument(
        "--simulate",
        choices=simulations,
        help="a simulated treadmill that misbehaves; without this, it behaves as the real one did",
    )
    p_window.add_argument("--recordings", type=Path, default=Path("recordings"), help="folder for the recordings")
    p_window.add_argument(
        "--real", action="store_true", help="move the REAL belt: pick the treadmill in the window, and type a confirmation"
    )
    common(p_window)
    p_window.set_defaults(func=cmd_window)

    p_belt = sub.add_parser("belt-test", help="start, set a speed, hold it and stop, on a simulated treadmill")
    p_belt.add_argument("--speed", type=float, help=f"km/h, in steps of 0.1, from {ftms.MIN_KMH} (default {DEFAULT_SPEED})")
    p_belt.add_argument("--hold", type=float, help="seconds to hold the speed (default 20)")
    p_belt.add_argument(
        "--long", action="store_true", help="the longer test: several speeds (about 60 s)"
    )
    p_belt.add_argument(
        "--simulate",
        choices=simulations,
        help="a simulated treadmill that drops speeds during a start countdown, ignores them, "
        "gives no clear speed unit, runs too fast, starts again when Stop is repeated, stays on "
        "\"stopping\" after Stop, or loses the connection (which ends a belt test)",
    )
    p_belt.add_argument("--recordings", type=Path, default=Path("recordings"), help="folder for the recording")
    p_belt.add_argument("--real", action="store_true", help="move the REAL belt, after a typed confirmation")
    pick = p_belt.add_mutually_exclusive_group()
    pick.add_argument("--index", type=int, help="with --real: pick by index in the list this scan prints")
    pick.add_argument("--name", help="with --real: pick by exact name, e.g. LJJ-071B9F")
    common(p_belt)
    p_belt.set_defaults(func=cmd_belt_test)

    p_status = sub.add_parser(
        "fitshow-status", help="ask for the status and speed range on the FitShow channel, on a simulated treadmill"
    )
    p_status.add_argument("--simulate", choices=["silent"], help="a simulated treadmill that never answers")
    p_status.add_argument("--recordings", type=Path, default=Path("recordings"), help="folder for the recording")
    p_status.add_argument("--real", action="store_true", help="ask the REAL treadmill, after a typed confirmation")
    pick = p_status.add_mutually_exclusive_group()
    pick.add_argument("--index", type=int, help="with --real: pick by index in the list this scan prints")
    pick.add_argument("--name", help="with --real: pick by exact name, e.g. LJJ-071B9F")
    common(p_status)
    p_status.set_defaults(func=cmd_fitshow_status)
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
