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
treadmill may send no frames at all. `listen` labels the supported speed range (`2ad4`) as
km/h, as the FTMS standard prescribes; on this treadmill those numbers are miles per hour.

If your treadmill advertises under another name, add its prefix to
`name_prefixes` under `[scan]` in `config.toml`.

If no device matches, the app says so and exits. If it cannot tell which
characteristics to use, copy `config.example.toml` to `config.toml` and set the
UUIDs there.

## Belt test

```sh
uv run treadmill belt-test                      # rehearse on a simulated treadmill
uv run treadmill belt-test --speed 2.5 --hold 5 # another speed (0.1 steps) and time
uv run treadmill belt-test --long               # the longer test, about 90 s
```

Commands go over the treadmill's own FitShow channel (`fff2`), because it refuses control
over FTMS, the standard Bluetooth fitness service. Speed, distance and time are still read
over FTMS. Nothing is ever written to the FTMS control point.

**Speeds are real km/h** everywhere in the app: what you ask for, what it shows, the cap and
the recording's `speed_kmh`. The one exception is the supported speed range that `listen`
prints: it is labelled km/h, but its numbers are mph. The treadmill itself counts in tenths of
a mile per hour, which the owner found by timing the belt at its slowest speed; the app
converts. Its steps are 0.16 km/h apart, so the speed sent is up to 0.08 km/h off the one you
ask for, unless the cap lowers it: 1.6 becomes 1.61 km/h (1 mph, sent as `0a`) and 2.0 becomes
1.93. The slowest speed is 1.6 km/h (1 mile per hour); a lower one is refused.

**Before start**, the app asks for the treadmill's state and its speed range. Only the answer
known from this treadmill (`50 02 64 0a 00`) is taken as miles per hour; with any other the unit
is not known and the belt could run too fast. Without that answer, a resting state (idle or
ended) and a set speed of 0, the app explains why and ends without sending start.

**Then** it starts, sets the speed (1.6 km/h), holds it (20 s) and stops. After each command it
prints whatever the treadmill answers, in raw bytes, and the state it reports. The app also
asks for the state once a second; the speed and the state stay on the screen.

**The speed shown is the one the treadmill says it is set to**, not the belt's: on the real
treadmill it showed its slowest speed, 1.6 km/h, during the start countdown and until a run
had ended. It proves neither that the belt moves nor that it stands still, and the app cannot
notice a belt that runs faster than its setting.

**Stop** goes ahead of anything else. The app sends it at the end, when you press **Ctrl-C**
(**Ctrl-Z** does the same; it does not suspend the app), and when:

- a command cannot be written, or the connection drops,
- the treadmill says for 3 seconds that it is set to more than 0.3 km/h above the speed asked
  for; they begin again each time that speed has dropped by 0.1 km/h,
- the treadmill no longer reports the speed it is set to, for more than 3 seconds,
- the treadmill reports an error, the safety key, or that it was stopped or paused by
  somebody else.

**Stop is accepted** when the treadmill, asked after Stop was sent, reports that it is stopping,
ended or idle. While it goes on reporting that, the app sends no further Stop, also when you
press Ctrl-C again, and tells you why: in a real run on 2026-12-30, repeated Stops were
followed by a new start. If Stop could not be written, or the treadmill reports nothing or
anything else, Stop is sent again after at most about a second, or when you press Ctrl-C. A
Ctrl-C within 0.4 seconds of a Stop first gives the treadmill that long to answer.

- Such a repeated Stop may itself start the belt again, if the treadmill had accepted the
  first one but the app did not see that.
- An error, the safety key and a pause are not acceptance either: Stop is then repeated until
  the state changes or the connection drops.
- If writing Stop hangs, the repeat takes about two seconds.

The app says **"Stopped"** only after the treadmill has reported ended or idle for 10 seconds
without a break. A speed of 0 does not count. The app cannot see the belt, so it asks you to
check that it really stands still.

**If the treadmill has not ended within 5 seconds**, the app tells you to **pull the power plug**
and repeats that every 5 seconds. It says so at once when the treadmill reports a new start
after it had accepted Stop, or stops reporting its state for more than 3 seconds; it then also
sends Stop again, and the exit code is 1 even if that Stop is confirmed. There is no other way
out while the app is connected: pulling the plug also ends it, because the connection drops.

The exit code is 0 only when Stop was confirmed in time, nothing went wrong and the recording
is complete. It is 1 when the test ran to its end but the treadmill never reported a
countdown, a running state or a set speed above 0 after start: that shows neither that start
works nor that Stop does.

No speed above the cap is ever sent. The cap is 10.0 km/h, or a lower `max_kmh` (at least 1.7)
under `[speed]` in `config.toml`; it is first rounded down to 0.1 km/h. A higher request is
lowered to the fastest step that is not above the cap, 9.98 km/h for a cap of 10, and the app
says so. A request equal to the cap is lowered too when its nearest step is above the cap: 5.4
with a cap of 5.4 becomes 5.31.

Every run that begins leaves a recording in `recordings/` (`--recordings DIR` to change
that); a request refused beforehand, such as a bad speed, leaves none. It holds one JSON
object per line, with its time, channel and raw bytes, for each question, command, answer
(`fff1`) and FTMS notification, and one for the speed unit. The first line says whether the
run was simulated. A Stop's line holds `since_stop_ms`, the milliseconds from the moment Stop was
asked for, by you or by the app itself, to the write; the timed repeats have `"repeat": true`
instead.

`--simulate` picks a simulated treadmill that behaves differently:

| Option | What it rehearses |
|---|---|
| `countdown` | a 5 s start countdown, during which speeds are dropped |
| `ignores-speed` | speeds are answered but never applied |
| `unclear-unit`, `no-unit` | no clear speed unit: the belt is not started, exit code 1 |
| `too-fast` | the treadmill reports a speed 60% too high and is stopped, exit code 1 |
| `stop-restarts` | as the real one on 2026-12-30: a 3 s countdown, the set speed reported as the speed, and a new start if Stop is repeated while it is stopping |

With `--simulate`, the recording's first line names the choice, as `"simulate": "countdown"`.

### The longer test

`--long` runs a fixed sequence, so it takes no `--speed` or `--hold`. Steps 2 to 6 are
each held for 15 seconds:

1. start
2. ask for 2.4 km/h right after start
3. ask for 2.4 km/h again
4. ask for 2.0 km/h (the nearest step is 1.93, shown as 1.9)
5. pause
6. resume
7. stop

Asking for 2.4 twice shows what the treadmill does with a speed sent right after start.
The simulated treadmills differ there:

| Option | Last speed in step 2 | Last speed in step 3 |
|---|---|---|
| none: applies speeds at once | 2.4 | 2.4 |
| `--simulate countdown`: accepts but drops speeds during a 5 s start countdown | 1.6 | 2.4 |
| `--simulate ignores-speed`: accepts speeds but never applies them | 1.6 | 1.6 |

In the recording, a line with `"kind": "step"` marks where each step begins, and every
command has a `step` too. A Stop sent early carries the step it interrupted. The set speed is
bytes 3 and 4 of each `2acd` notification, low byte first, in 0.01 mph: `96 00` is
1.5 mph, which is 2.4 km/h.

Each command is written once; only Stop is ever repeated.

If the treadmill reports a pause after start that the app did not ask for, somebody paused
it at the treadmill. Either test then ends with Stop at once, so it does not start the belt
again. The app cannot notice a pause that the treadmill does not report, or tell a pause by
hand in step 5 from its own: step 6 then starts the belt again.

### On the real treadmill

`--real` runs the same test, short or longer, on the real treadmill and **moves the
belt**. Pick the device with `--name` or `--index`, or at the prompt. The app shows the
safety conditions and connects only after you type the exact confirmation text. Run the short
test first, and keep the plug within reach: **Stop may not work**.

- Start, a change of speed and Stop have worked on this treadmill, and the plug has stopped the
  moving belt. Stop during the start countdown has never been tried on it.
- It ignored pause: the belt ran on. A start sent to the running belt set it back to its slowest
  speed. So in the longer test, stay off the belt until the test says it is complete.
- The app cannot notice a belt that runs too fast. The belt's real speed was measured only at the
  slowest one.
- If Bluetooth drops, the belt runs on, and only the plug stops it.

## FitShow status check

On 2026-12-28 the treadmill refused control over FTMS (docs/hardware/fs-9f1b07.md). This
check finds out whether its other channel, FitShow's own, answers, and in which speed unit:

```sh
uv run treadmill fitshow-status                    # rehearse on a simulated treadmill
uv run treadmill fitshow-status --simulate silent  # one that never answers
uv run treadmill fitshow-status --real             # ask the real one, after a typed confirmation
```

It asks "what is your status?" (`02 51 51 03`) and then "what is your speed range?"
(`02 50 02 52 03`), each up to three times. It shows the raw answers and the speed unit they
point to, and records everything the treadmill sends. It has no command that starts, stops
or changes the belt, so **it cannot stop the belt either**: keep the plug within reach. It
does not ask if the belt already moves or its speed is not reported. Ctrl-C ends the check.
The exit code is 0 only when a status and a clear speed unit came back and the belt stayed
still.

## Hardware notes

What this unit actually exposes is recorded in
[docs/hardware/fs-9f1b07.md](docs/hardware/fs-9f1b07.md).
