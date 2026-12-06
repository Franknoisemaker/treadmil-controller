# Treadmill BLE control

Drives a FitShow `FS-9f1b07` treadmill over Bluetooth LE from a Mac. For now the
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
uv run treadmill scan                     # list nearby devices; * marks FS- treadmills
uv run treadmill listen --name FS-9f1b07  # connect and print raw frames
uv run treadmill listen --index 0         # or pick by index (listen prints its own list)
uv run treadmill listen                   # or scan, then choose an index at the prompt
```

`listen` prints its own scan list and the device it connects to (indexes can shift
between scans, so `--name` is the safer pick). It logs every service and characteristic with its properties and the write
and notify channels it picked. It then prints each notification as
`HH:MM:SS.mmm  02 51 03 ...` until you press **Ctrl-C**.

If no device matches, the app says so and exits. If it cannot tell which
characteristics to use, copy `config.example.toml` to `config.toml` and set the
UUIDs there.

## Hardware notes

What this unit actually exposes is recorded in
[docs/hardware/fs-9f1b07.md](docs/hardware/fs-9f1b07.md).
