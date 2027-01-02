# Treadmill BLE control

Drives a FitShow treadmill (the owner's unit: `FS-9f1b07` in the FitShow app, advertising as `LJJ-071B9F`) over Bluetooth LE from a Mac. The app
finds the treadmill, shows its GATT layout and prints the raw frames it sends. You can drive
a whole **run** with single keys or from a [window](#a-run-in-a-window), and there is a **belt test** (start, set a speed, hold,
stop). All of them use a simulated treadmill by default, where nothing can move. `scan` and `listen` never send a command.

## Install

Needs [uv](https://docs.astral.sh/uv/) (it fetches Python 3.11+ if needed).

```sh
uv sync          # installs bleak, PySide6 and pytest into .venv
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

## A run

```sh
uv run treadmill run                            # on a simulated treadmill that behaves as the real one did
uv run treadmill run --simulate stays-stopping  # one that never confirms Stop; see the belt test for the others
uv run treadmill run --simulate link-drops      # one whose connection drops about 10 s after it runs
uv run treadmill run --real                     # MOVES THE REAL BELT, after a typed confirmation
```

It needs an interactive terminal. Each action is one key, without Enter; capitals work too:

| Key | What it does |
|---|---|
| `s` | start; only sent to a treadmill that reports idle or ended, and only once (after a reconnect to a treadmill at rest, once more) |
| `u`, `d` | faster, slower: 0.2 km/h for each press, from 1.6 km/h up to the cap. A key held down counts as one press, or two, unless the Mac's key repeat is set slower than usual |
| **Space** | **Stop**, at once and ahead of everything. It also ends the run |
| `y` | "the belt stands still"; only when the app asks, see below |
| `r` | reconnect, after the connection dropped; one press is one attempt, see below |

Ctrl-C stops too, and so do Ctrl-Z, a kill and closing the terminal. Any other key does nothing.
To go again after a Stop, begin a new run. There is no pause: the treadmill ignores that command.

The bottom line shows the state, the speed the treadmill says it is **set to** (not what the belt
does), the time and the distance. The real treadmill has always reported a distance of 0.

- **A speed asked for before the belt runs waits** until the treadmill reports running, because it
  drops earlier ones. Only the latest is sent. Stop cancels it, and the app says so.
- **A speed that does not take is sent again**, at most 3 times in all: when it could not be
  written, or when the treadmill does not report it as its set speed 2 seconds later. Each failure
  is shown. After the third the app gives that speed up with a warning, the run goes on, and the
  next press counts from the speed the treadmill is set to. A newer speed or Stop replaces the retry.
- **Stop before start** is sent as well, because the belt may still run from an earlier connection.
  While the app is still connecting, Stop only ends the app. If the treadmill still reports
  "stopping" from an earlier run, this Stop could start the belt again; the app says so. Pull the
  power plug instead: the connection then drops, and Ctrl-C leaves without sending Stop.
- Stop is repeated and confirmed as in the belt test below, and the app stops the belt for the same
  reasons, except that a dropped connection does not end a run.
  A speed counts as too high only when it is more than 0.3 km/h above both the new speed and the
  last one the treadmill took over, until it takes over the new one.

**When the treadmill stays on "stopping"**, as it did on 2026-12-31, the app says after 5 seconds
that the stop is not confirmed, and to pull the power plug if the belt moves. Look at the belt:
if it stands still, press `y`. The app then ends without sending anything more, because another
Stop could start the belt again. The recording says that you confirmed the stop, not the
treadmill, and the exit code is 1. This works in the belt tests too, when they run at a terminal.
If you closed the terminal, nobody can press `y`: once the treadmill has accepted Stop and then
reported "stopping" for a minute without a break, the app ends by itself. It sends nothing more,
disconnects, and the recording says that the stop was not confirmed. This holds for belt tests too.

**When the connection drops**, the app says so at once. The belt runs on, and **the app can no
longer stop it: if it is moving and should not, pull the power plug.** The bottom line begins with
`NOT CONNECTED`, and the speed and state in it are marked `OLD`. Whatever was waiting or not yet
confirmed is cancelled and never sent later, and keys other than these do nothing but say why:

- `r` tries to reconnect, once, for up to 30 seconds. If that fails, the app says why and what to
  check: the treadmill switched on, in range, and no other app connected to it. It does not retry by
  itself; press `r` again.
- **Ctrl-C** (or a kill, or closing the terminal) leaves the app. Nothing is sent, and the exit code is 1.
- Space cannot stop the belt now. The app says so, stays, and does not remember it.

Once connected again, Space works at once. If the belt still runs from this run's start, the app
says at which set speed, and `u`, `d` and Space work as before, without a new start; the next press
counts from that speed. The app itself sends no command because of the reconnect. If a Stop was
not confirmed before the drop, it says so and leaves it to you to press Space again. If the
treadmill is at rest, `s` can start it again.

**When nothing is heard from the treadmill for 5 seconds** although the connection has not dropped,
the app warns once and marks the readings `OLD`. Stop is still sent. On a belt that this run
started, the app has by then already sent Stop itself, because the speed was no longer reported.
The exception is after a reconnect: until the app has seen the belt run since then, it sends no Stop
by itself, and you have to press Space.

**The screen stays on and the Mac awake** from connecting until a run or belt test has ended and the
treadmill is disconnected, also while the connection is lost or Stop is not yet confirmed. So the
screen saver does not start, the Mac does not lock by itself, and the first press of Stop is not
lost to waking the screen. macOS's `caffeinate` does this; it changes no settings, and however the
app ends, the Mac then sleeps as you have set it. If `caffeinate` does not work when the run begins,
the app warns that the screen may go dark, that the first press of Stop may then be lost, and that the Mac may go to
sleep; the run goes on. Closing the lid still puts a MacBook to sleep, and you can still lock the
Mac yourself.

**Exit code**: 0 when the treadmill confirmed your Stop in time, nothing went wrong and the
recording is complete; otherwise 1. That can be 0 after a drop too, if you reconnected and your last
Stop was confirmed; it is 1 if you left while not connected, or if an earlier Stop was not confirmed
before a drop. After the terminal was closed it is 120, whatever happened: see
the recording's last line.

The recording is `recordings/run-….jsonl`, in the same format as the belt test's. It covers all
connections of the run. These lines are about the connection, each with its time:

| `kind` | What happened |
|---|---|
| `disconnect` | the connection dropped. When you end the run there is none |
| `reconnect` | you asked to reconnect; `attempt` counts them |
| `reconnect-result` | how that `attempt` ended: `connected`, and the `reason` of a failure |
| `taken-over` | after a reconnect, the belt still ran from this run's start; `state` and `set_kmh` |
| `silent`, `heard-again` | no data for 5 seconds, and the first after that |
| `let-go` | the app gave up waiting on "stopping", because the terminal was closed |

The last line, `end`, holds the readings of the last connection that worked. For each speed
command, `treadmill.recording.speed_changes` tells whether the treadmill reported that speed
within 5 seconds and kept it until the next command.

## A run in a window

```sh
uv run treadmill window                            # a simulated treadmill that behaves as the real one did
uv run treadmill window --simulate stays-stopping  # or any other that `run` can simulate
uv run treadmill window --real                     # MOVES THE REAL BELT, after a typed confirmation in the window
```

The window drives the same run as `treadmill run`, with the same steps, limits, warnings and recording
(`"command": "window"` in its first line). Unlike there, a run goes on if its recording cannot be made. Without `--real` it drives **only a simulated treadmill**, and cannot be
switched to the real one while it is open. The title and the top line always say which of the two it is.
`--recordings`, `--config` and `--timeout` work as for `run`; for `--real` see
[below](#the-window-on-the-real-treadmill).

- **Stop** is the big red button. It acts as soon as the mouse button goes down. While the window is in front,
  **Space** is always Stop too, whichever button is selected. With another app in front, no key reaches it.
- The letters `s`, `u`, `d`, `y` and `r` do the same as in the terminal; the buttons show theirs.
  A Start or Faster that reaches the app more than a second late,
  because the window did not respond, is not carried out, and the app says so.
- The top line also shows the connection: `NOT CONNECTED`, `CONNECTING`, `CONNECTED`, `CONNECTED, NO DATA` or, white on
  red, `CONNECTION LOST`, and `CONNECTION LOST, RECONNECTING` during an attempt. See
  [below](#losing-the-connection-in-the-window).
- Under it are the state, the speed the treadmill is **set to**, the time, a speed that still waits
  to be sent, and the running time and distance of the whole workout. What is not known yet says "unknown". All
  messages are at the bottom, and can be scrolled back to.
- Once the belt was started, a line under the heading shows where the [workout's CSV](#the-workout-csv) is. It turns
  purple for as long as that CSV or a recording is missing or incomplete.
- A warning to **pull the power plug** stands on yellow until the run has ended and the stop was confirmed,
  or until the app has reconnected. A warning that the treadmill is silent ends when it is heard again. Milder
  advice about the plug, such as a normal stop gives too, is only among the messages.
- When the treadmill stays on "stopping", the button **The belt stands still** appears below Stop. It does the
  same as `y`.
- **New run**, after a run has ended and its stop was confirmed, connects again and begins at the slowest speed.
  The belt starts only when you press Start. Each run has its own recording; all of them share one workout CSV.
- A run that never connected says so at the top, and why.

### Losing the connection in the window

The belt runs on when Bluetooth drops, and **the app can no longer stop it: if it is moving and should not, pull the
power plug.** Within a second the window shows `CONNECTION LOST` in white on red, and that advice on yellow if start
was sent in this run. State, set speed and elapsed time are greyed and marked `OLD`. Start, Faster and Slower are
disabled. Stop stays enabled, but it only says that it cannot be sent; it is not remembered for later.

- **Reconnect** (`r`) then stands in the place of New run. One press is one attempt, of up to 30 seconds; a double click
  or a held key counts as one. Meanwhile the label says `CONNECTION LOST, RECONNECTING`, and you can close the window.
  On the real treadmill you need not scan or type the confirmation again. The app never tries by itself.
- **If it fails**, the reason stands on yellow, with the advice about the plug if start was sent. Press Reconnect
  again, or close the window.
- **If it works**, the yellow goes, and the heading says what the treadmill reports: that the belt is moving or about to
  move, and its set speed once that is known, or that it is at rest. Faster, Slower and Stop work on a moving belt,
  Start on one at rest. The app itself has sent only questions. If a Stop was not confirmed before the drop, that
  stands on yellow until the run is over or you start again.

When the treadmill is connected but sends nothing for 5 seconds, the window shows `CONNECTED, NO DATA`, the warning on
yellow, and the readings as `OLD`. Stop is still sent. All of it goes when data comes again.

### Leaving, errors and the exit code

**Leaving**: close the window, quit, press Ctrl-C in the terminal, or close the terminal. If start was sent, the app
sends Stop first, and the window stays open until the treadmill or you confirmed the stop, or the connection dropped. Unlike
`run`, it never gives up waiting by itself, also after the terminal was closed: the window is still there
to confirm in. If nothing was started, it closes at once and sends nothing. What was said while closing
is also printed in the terminal, as it comes up.

A window that is busy or hangs does not delay Stop: the treadmill is driven apart from it, and Ctrl-C works even
then. The one exception is a window that hangs for good on a treadmill that stays on "stopping": nobody can confirm
the standstill there, so only pulling the plug ends the app, because the connection then drops. macOS may slow
down an app whose window is hidden or covered; that has not been tried yet, so keep the window visible.

If the window's own code fails, the app sends Stop if this run may have started the belt, and shows and prints the
error. During a run it also records it, as `window-error`.

**Exit code**: that of the worst run, as for `run`; a run that you closed before starting anything counts as 0,
unless its connection was lost. It is also 1 if the workout CSV or a recording is still missing or incomplete at the end.
A connection that failed counts as 1, even if a later try worked. Closing the window
before you confirmed a treadmill is 0, also after a scan that failed.
It is 1 after an error in the window, and when the window still hangs 5 seconds after everything else is over:
the app is then ended without it.

The window needs PySide6 (`uv sync` installs it). All other commands work without it. It is kept below 6.12,
because later versions no longer install on macOS 13.

### The workout CSV

A **workout** is everything from the first start until you close the window, breaks included. It leaves one CSV,
`workouts/workout-<date>-<time>-simulated.csv` or `…-real.csv`. Without a start there is none. It opens in Numbers and
Excel as a table (commas, decimal points, UTF-8). In Excel this holds where the Mac's region uses a decimal point, such
as Mexico or the US; with a decimal comma, the file has to be imported, with the comma as separator. When a run ends, the messages show its path, the results so far, and
the total running time and distance; the final ones are also printed in the terminal.

The CSV has a row for everything that happens, written as it happens: after a crash only the last moment is missing.
Every file has the same columns; a cell that does not apply is empty.

| Column | What it holds |
|---|---|
| `time` | local date and time |
| `workout_s` | seconds since the workout began |
| `run` | 1 for the first run, and so on, also for runs that never connected or started. A break belongs to the run before it |
| `treadmill` | `simulated` or `real` |
| `event` | what the row is about, see below |
| `state` | the treadmill's state, as far as it is known |
| `set_speed_kmh` | in a `reading`: the speed the treadmill says it is set to, in real km/h |
| `elapsed_s` | in a `reading`: the treadmill's own clock |
| `running_s` | how long the belt has run in this workout |
| `distance_m` | the distance of this workout so far |
| `distance_kind` | `estimate`, `treadmill` or `none`, see below |
| `distance_factor` | the correction factor that is in `distance_m`; only for an estimate |
| `command` | `start`, `speed` or `stop` |
| `command_speed_kmh` | the speed that was sent, after rounding to the treadmill's steps |
| `result` | in a `result`: what became of that command |
| `result_after_s` | seconds from the command to its result |
| `stop_delay_ms` | milliseconds from the moment Stop was asked for, by you or the app, to its write. The app's timed repeats have none |
| `detail` | messages, reasons and everything else, in words |

| `event` | When |
|---|---|
| `workout-start`, `workout-end` | the first start, and the window was closed. The end has the results and totals in words. Without it the app was killed |
| `run-start`, `run-end` | a run begins (the first one in the CSV at its start) and ends; `detail` says how, and who confirmed the stop |
| `reading` | the treadmill reported speed and time, about once a second |
| `state` | the state changed |
| `command` | a start, speed or Stop was sent |
| `result` | of a speed: `yes` if the treadmill reported it within 5 seconds and within 0.1 km/h, else `no`. Of start and Stop: `accepted`. `interrupted`: a newer speed, Stop, a lost connection or the end came first |
| `write-failed` | a command could not be written |
| `message` | what the window said |
| `disconnect` | the connection was lost without you asking for it. `detail` says if the distance has a gap |
| `reconnect`, `reconnect-result`, `taken-over`, `silent`, `heard-again`, `let-go` | as in the [recording](#a-run) |
| `standstill-confirmed` | you said that the belt stands still |
| `unit`, `notification`, `window-error` | the speed unit, other raw data from the treadmill, and an error of the window |

**The three goals**, from the CSV alone:

1. *Speed changes stick*: among the rows with `event` = `result` and `command` = `speed`, the share of `yes` in
   `yes` and `no`. `interrupted` does not count. A speed that is sent again is judged again.
2. *Stop is immediate*: the largest `stop_delay_ms`.
3. *The connection holds*: the number of `disconnect` rows, and the last `workout_s` for how long the workout was.

**The distance is an estimate.** The real treadmill has always reported 0, so the app adds up the set speed times the
running time, by the treadmill's own clock. The countdown, the time after Stop was accepted, and gaps of more than
3 seconds between two readings add nothing. To correct it, walk or measure a known distance and set the factor in
`config.toml`; it applies to later workouts, and never changes a speed that is sent or shown. Older CSVs stay as they
are, and hold all it takes to work out their distance again.

**A lost connection leaves a gap in the distance.** What the belt does without a connection is not known, so nothing is
added to the distance or the running time. Unless the treadmill was last known to be at rest, the `disconnect` row says
so, and so do the results after the run and in `workout-end`, with how often and for how long in all. A gap lasts until
the app was connected again or the run ended. With `kind = "none"` there is no word of it.

```toml
[workouts]
folder = "~/Documents/Treadmill"  # created if missing; without this, "workouts" where you start the app

[distance]
kind = "estimate"   # or "treadmill" for its own count (also only while it runs), or "none"
factor = 1.05       # 0.5 to 2.0, for the estimate only
```

A wrong or misspelled setting is refused before the window opens.

**Logging never gets in the way.** If the folder cannot be made, or the disk is full or hangs, the run goes on and Stop
is as fast as ever. The window then says `MISSING`, `INCOMPLETE` (nothing more is written to that file) or
`INCOMPLETE so far` (something has waited for more than 2 seconds), for the CSV and for the run's recording alike.
The messages give the full reason.

### The window on the real treadmill

`treadmill window --real` needs a person at an interactive terminal, and takes neither `--simulate` nor `--name` or
`--index`: you pick the treadmill in the window. Close FitShow, Kinomap and other apps that use it first.

1. **Scan.** It begins by itself and takes 5 seconds (`--timeout`). If macOS asks whether the app may use Bluetooth,
   allow it. A scan that gets no answer is given up 30 seconds after its time.
2. **Pick.** The list shows each device's name and address. Likely treadmills are marked and come first, but none is
   picked for you. Select yours and press **Go on**. If nothing was found, or Bluetooth is off or not allowed, the
   window says what to do; **Scan again** starts over and forgets the pick.
3. **Confirm.** The window shows the same safety conditions, treadmill and speed cap as `run --real`. Type
   the confirmation text exactly and press **Connect** or Enter. Nothing connects before that.
4. **Connect.** The top says "Connecting", then "Connected", or why it failed. The belt starts only when you press Start.

After a failed connection, or a run whose stop was confirmed, **New run** connects to the same treadmill again without a
new scan or text. **Another treadmill** begins again with a scan, and whatever you pick then has to be confirmed
anew, even the same one. Nothing is remembered once the window is closed.

**Space is Stop, except while you type the confirmation**: in that text field it types a space. There is no connection
then, so there is nothing to stop. As soon as the app begins to connect, Space is Stop again everywhere. The Stop button
is there all the time; before a connection it only says that nothing is connected.

## Belt test

```sh
uv run treadmill belt-test                      # rehearse on a simulated treadmill
uv run treadmill belt-test --speed 2.5 --hold 5 # another speed (0.1 steps) and time
uv run treadmill belt-test --long               # the longer test, about 60 s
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

**Then** it starts, waits until the treadmill reports running (at most 15 s, else it stops with
exit code 1), sets the speed (1.6 km/h), holds it (20 s) and stops. After each command it
prints whatever the treadmill answers, in raw bytes, and the state it reports. The app also
asks for the state once a second; the speed and the state stay on the screen.

**The speed shown is the one the treadmill says it is set to**, not the belt's: on the real
treadmill it showed its slowest speed, 1.6 km/h, during the start countdown and until a run
had ended. It proves neither that the belt moves nor that it stands still, and the app cannot
notice a belt that runs faster than its setting.

**Stop** goes ahead of anything else. The app sends it at the end, when you press **Ctrl-C**
(**Ctrl-Z** does the same; it does not suspend the app) or **Space**, and when:

- a command cannot be written, or the connection drops,
- the treadmill says for 3 seconds that it is set to more than 0.3 km/h above the speed asked
  for; they begin again each time that speed has dropped by 0.1 km/h,
- the treadmill no longer reports the speed it is set to, for more than 3 seconds,
- the treadmill reports an error, the safety key, or that it was stopped or paused by
  somebody else,
- the treadmill reports idle or ended after it had reported a countdown or running
  (on the FitShow channel, `fff1`). If it has reported neither there since start, such a report
  may be a late one from before it: it then counts only when it still comes 2 seconds after the
  first set speed above 0.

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
sends Stop again, and the exit code is 1 even if that Stop is confirmed. Pulling the plug also
ends the belt test, because the connection drops. The only other ways out are for a treadmill that
accepted Stop but stays on "stopping": the `y` key, or a closed terminal (see [A run](#a-run)).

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
(`fff1`) and FTMS notification, and one for the speed unit, each change of the named state, a
dropped connection and how it all ended. The first line says whether the
run was simulated. A Stop's line holds `since_stop_ms`, the milliseconds from the moment Stop was
asked for, by you or by the app itself, to the write; the timed repeats have `"repeat": true`
instead.

`--simulate` picks a simulated treadmill that behaves differently, for the belt test or a run:

| Option | What it rehearses |
|---|---|
| `countdown` | a 5 s start countdown, during which speeds are dropped |
| `ignores-speed` | speeds are answered but never applied |
| `unclear-unit`, `no-unit` | no clear speed unit: the belt is not started. The belt test ends with exit code 1; a run waits for your Stop |
| `too-fast` | the treadmill reports a speed 60% too high and is stopped, exit code 1 |
| `stop-restarts` | as the real one on 2026-12-30: a 3 s countdown, the set speed reported as the speed, and a new start if Stop is repeated while it is stopping |
| `stays-stopping` | as the real one on 2026-12-31: Stop is accepted, but the state stays "stopping" |
| `link-drops` | the connection drops once, about 10 s after the belt runs, and the first attempt to reconnect fails. The belt runs on meanwhile. A belt test ends there, with exit code 1 |

With `--simulate`, the recording's first line names the choice, as `"simulate": "countdown"`.

### The longer test

`--long` runs a fixed sequence, so it takes no `--speed` or `--hold`. Steps 2 to 4 are
each held for 15 seconds:

1. start
2. ask for 2.4 km/h right after start
3. ask for 2.4 km/h again
4. ask for 2.0 km/h (the nearest step is 1.93, shown as 1.9)
5. stop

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

In both belt tests each command is written once; only Stop is ever repeated.

If the treadmill reports a pause, somebody else paused it: the app has no pause. The test then
ends with Stop at once.

### On the real treadmill

`--real` runs the same test, short or longer, on the real treadmill and **moves the
belt**. Pick the device with `--name` or `--index`, or at the prompt. The app shows the
safety conditions and connects only after you type the exact confirmation text. Run the short
test first, and keep the plug within reach: **Stop may not work**.

- Start, a change of speed and Stop have worked on this treadmill, and the plug has stopped the
  moving belt. Stop during the start countdown has never been tried on it.
- The longer test changes the speed by itself: stay off the belt until it says it is complete.
- The app cannot notice a belt that runs too fast. The belt's real speed was measured only at the
  slowest one.
- If Bluetooth drops, the belt runs on, and only the plug stops it. A belt test does not reconnect.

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
