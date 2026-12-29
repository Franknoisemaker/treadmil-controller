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
uv run treadmill belt-test --long               # the longer test, about 75 s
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

### The longer test

`--long` runs a fixed sequence, so it takes no `--speed` or `--hold`. Steps 3 to 7 are
each held for 15 seconds:

1. take control
2. start
3. ask for 2.0 km/h right after start
4. ask for 2.0 km/h again
5. ask for 1.5 km/h
6. pause
7. resume
8. stop

Asking for 2.0 twice shows what the treadmill does with a speed sent right after start.
`--simulate` picks a simulated treadmill that behaves differently, to rehearse that:

| Option | Last speed in step 3 | Last speed in step 4 |
|---|---|---|
| none: applies speeds at once | 2.0 | 2.0 |
| `--simulate countdown`: accepts but drops speeds during a 5 s start countdown | 1.0 | 2.0 |
| `--simulate ignores-speed`: accepts speeds but never applies them | 1.0 | 1.0 |

With `--simulate`, the recording's first line names the choice, as `"simulate": "countdown"`.

In the recording, a line with `"kind": "step"` marks where each step begins, and every
command has a `step` too. A Stop sent early carries the step it interrupted. The speed is
bytes 3 and 4 of each `2acd` notification, low byte first, in 0.01 km/h: `c8 00` is 2.0.

The treadmill's answers do not say which of two similar commands they belong to. When the
app cannot tell, it says so and sends the later command again, so a command can appear
twice within a step.

If the treadmill reports a pause after start, in any step but 6, somebody paused it at the
treadmill. The test then ends with Stop at once, so it does not start the belt again. The
app cannot notice a pause that the treadmill does not report, or tell a pause by hand in
step 6 from its own: step 7 then starts the belt again.

### On the real treadmill

`--real` runs the same test, short or longer, on the real treadmill and **moves the
belt**. Pick the device with `--name` or `--index`, or at the prompt. The app shows the
safety conditions and connects only after you type the exact confirmation text.

## FitShow status check

On 2026-12-28 the treadmill refused control over FTMS (docs/hardware/fs-9f1b07.md). This
check finds out whether its other channel, FitShow's own, answers at all:

```sh
uv run treadmill fitshow-status                    # rehearse on a simulated treadmill
uv run treadmill fitshow-status --simulate silent  # one that never answers
uv run treadmill fitshow-status --real             # ask the real one, after a typed confirmation
```

It asks "what is your status?" (`02 51 51 03`) up to three times and records everything the
treadmill sends. It has no command that starts, stops or changes the belt, so **it cannot
stop the belt either**: keep the plug within reach. It does not ask if the belt already
moves or its speed is not reported. Ctrl-C ends the check. The exit code is 0 only when a
status came back and the belt stayed still.

## Hardware notes

What this unit actually exposes is recorded in
[docs/hardware/fs-9f1b07.md](docs/hardware/fs-9f1b07.md).
