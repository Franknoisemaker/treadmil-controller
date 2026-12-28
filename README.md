# Treadmill BLE control

Drives a FitShow treadmill (the owner's unit: `FS-9f1b07` in the FitShow app, advertising as `LJJ-071B9F`) over Bluetooth LE from a Mac. The app
finds the treadmill, shows its GATT layout and prints the raw frames it sends. It can
also run a **belt test** (start, set a speed, hold, stop), which by default runs on a
simulated treadmill where nothing can move. `scan` and `listen` never send a command.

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

## Belt test

```sh
uv run treadmill belt-test                      # rehearse on a simulated treadmill
uv run treadmill belt-test --speed 2.5 --hold 5 # another speed (0.1 steps) and time
```

It takes control, starts, sets the speed (1.0 km/h), holds it (20 s) and stops,
printing each command with the treadmill's answer. **Ctrl-C** sends Stop ahead of
anything else (**Ctrl-Z** does the same; it does not suspend the app), and so does any
error or refusal once the belt may have started. If the app cannot confirm that the
belt stopped, it tells you to pull the power plug. The exit code is 0 only when Stop
was confirmed, nothing went wrong and the recording is complete.

No speed above the cap is ever sent. The cap is 10.0 km/h, or a lower `max_kmh`
under `[speed]` in `config.toml`.

Every run that begins leaves a recording in `recordings/` (`--recordings DIR` to change that); a
request refused beforehand, such as a bad speed, leaves none. It holds one
JSON object per line for each command, answer and notification, with its time,
channel and raw bytes. The first line says whether the run was simulated, and
Stop's line holds the milliseconds from the moment Stop was asked for, by you or by the
app itself, to the write.

`--real` runs the same test on the real treadmill and **moves the belt**. Pick the
device with `--name` or `--index`, or at the prompt. The app shows the safety
conditions and connects only after you type the exact confirmation text.

## Hardware notes

What this unit actually exposes is recorded in
[docs/hardware/fs-9f1b07.md](docs/hardware/fs-9f1b07.md).
