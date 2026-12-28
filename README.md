# Treadmill BLE control

Drives a FitShow treadmill (the owner's unit: `FS-9f1b07` in the FitShow app, advertising as `LJJ-071B9F`) over Bluetooth LE from a Mac. For now the
app only **listens**: it finds the treadmill, shows its GATT layout and prints the
raw frames it sends. It never sends a command.

## Install

Needs [uv](https://docs.astral.sh/uv/) (it fetches Python 3.11+ if needed).

```sh
uv sync          # installs bleak and pytest into .venv
uv run pytest    # runs the tests; no treadmill needed
```

## Run

Before you start, power the treadmill on, then **fully close FitShow, Kinomap and any
other app that uses the treadmill's Bluetooth**. The treadmill accepts only one
connection at a time. The first run may prompt macOS to grant Bluetooth access to your terminal.

```sh
uv run treadmill scan                     # list nearby devices; * marks likely treadmills (FS-, LJJ-)
uv run treadmill listen --name LJJ-071B9F # connect, read values, print raw frames
uv run treadmill listen --index 0         # or pick by index (listen prints its own list)
uv run treadmill listen                   # or scan, then choose an index at the prompt
```

`listen` prints its own scan list and the device it connects to (indexes can shift
between scans, so `--name` is the safer pick). It logs every service and characteristic with its properties and the write
and notify channels it picked. It then reads every readable value (model,
firmware, supported speed and incline range, ...), subscribes to every channel
the device can push data on, and prints each notification as
`HH:MM:SS.mmm  fff1  02 51 03 ...` (time, channel, raw bytes) until you press
**Ctrl-C**. Reading and subscribing send the treadmill no command; an idle
treadmill may send no frames at all.

If your treadmill advertises under another name, add its prefix to
`name_prefixes` under `[scan]` in `config.toml`.

If no device matches, the app says so and exits. If it cannot tell which
characteristics to use, copy `config.example.toml` to `config.toml` and set the
UUIDs there.

## Hardware notes

What this unit actually exposes is recorded in
[docs/hardware/fs-9f1b07.md](docs/hardware/fs-9f1b07.md).
