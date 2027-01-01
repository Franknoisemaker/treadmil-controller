---
title: 'Each workout leaves a CSV with an estimated distance'
type: feature
ticket: 3
created: '2026-12-31'
status: done
baseline_revision: '35154c32bd8c339dda147f37db5e08f3185bdb73'
route: full
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/tickets/story-each-workout-leaves-a-csv-with-an-estimated-distance.md'
warnings: [oversized]
deferred: []
---

<intent-contract>

## Intent

**Problem:** A workout in the window leaves only one JSONL recording per run. The three goals cannot be read from it at a glance, and the distance is always 0 because the treadmill does not count it.

**Approach:** The window feeds what its runs record into one CSV per workout, written on a thread of its own, with a distance estimated from set speed and running time. Folder, correction factor and kind of distance come from `config.toml`. All 10 requirements of the story (in `context:`) apply.

## Boundaries & Constraints

**Always:**
- Nothing on the run's or the window's thread ever touches the disk for the CSV or for a window run's recording: creating the folder, creating the file and writing happen on a background thread. No logging error reaches the run.
- A workout begins with the first start command written in this opening of the window and ends when the window is closed. Without a start no CSV and no folder.
- A missing or incomplete log is shown in the window for as long as that is true, at every stage, and makes the exit code 1.
- Factor and kind of distance only ever touch the distance, never a speed that is sent or shown.
- A wrong setting is refused before the window opens, naming the setting and what is allowed.

**Never:**
- No real Bluetooth, and never run `treadmill window --real` without stand-ins.
- No change to `control.py`, `run.py`, `ble.py`, `terminal.py` or `belt_test.py`, nor to recordings or output of the belt tests, the status check and the terminal run.
- No CSV from terminal commands, report over several workouts, charts or calories. No Reconnect button, connection panel or "distance has a gap" remark (3.4).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Two runs, one break | New run between | one CSV, every row with time and run number 1 or 2 | none |
| No start | connect, close | no CSV, no folder; nothing said about a log | none |
| Names taken | two workouts in one second | second file gets `-2` | none |
| Speed reported in time | sent, reported within 5 s and 0.1 km/h | result `yes`, with the seconds | none |
| Speed ignored | never reported, 5 s pass | result `no` | none |
| Cut short | newer other speed, Stop, drop or end before both | result `interrupted`; counted apart, not in the share | none |
| Same speed sent again | the app's retry | each command judged on its own; a retry does not interrupt | none |
| Countdown, after acceptance of Stop | readings with a set speed | no running time, no distance | none |
| Gap | over 3 s between two readings, or the treadmill's clock jumps over 3 s | adds nothing | none |
| `distance = "treadmill"` | its count resets between runs | increases are summed; factor not applied, its column empty | none |
| `distance = "none"` | | empty in the CSV, "off" in the window | none |
| Folder cannot be made | start | run goes on; "MISSING" shown, reason in the messages | exit 1 |
| Disk full mid-run | write raises | run goes on; "INCOMPLETE" shown; nothing more is written to that file | exit 1 |
| Disk hangs | oldest waiting row over 2 s old | shown as incomplete so far; gone once all is written | exit 1 if still so at the end |
| Recording cannot be made | window run | as the CSV: the run goes on. Today it refuses to run | exit 1 |
| App killed | mid-run | CSV readable up to the last row written | none |
| Bad config | unknown key or section, factor 0.4, 2.1, nan, true or text, empty folder, unknown kind | one sentence, exit 1, no window | none |

</intent-contract>

## Code Map

- `src/treadmill/panel.py` -- `_main.note` sees every record of a window run (`kind, channel, data, **extra`), on the run's thread: the one tap for the CSV. `say` sees every message, from any thread. `_work` begins and ends runs and returns when the owner leaves (also from waiting). `_one_run` calls `session.launch`. `view()` merges the alert in. The branch `if left:` in `_main` records past `note`; that needs no CSV.
- `src/treadmill/session.py` -- `launch` makes the `Recorder` itself and returns 1 when that raises; it prints `Recording: {path}` and INCOMPLETE. Only the window may get another behavior (an optional parameter).
- `src/treadmill/recording.py` -- `BackgroundWriter` (`put` never blocks), `Recorder` (creates files with `x` and `-2`, `_line` takes the time at `put`, stops after the first failed write), `REPORTED_WITHIN`, `speed_changes`. Reuse; `Recorder` must go on raising `RecordingError` for the terminal commands.
- `src/treadmill/control.py` -- read only. Records: `command` (bytes; for Stop `since_stop_ms`, or `repeat` for its own repeats), `write-failed` (`error`), `notification` (channel `2acd` holds speed and elapsed), `state` (`state=` in words, on change, AFTER the notification that brought it; `running` exactly), `disconnect` (only drops nobody asked for), `reconnect`, `reconnect-result`, `taken-over`, `silent`, `heard-again`, `standstill-confirmed`, `let-go`, `unit`; `question` and `answer` are of no interest. `session.conduct` records `end` (`outcome`, `stop`, `stop_confirmed`, `stop_confirmed_by`, `exit`).
- `src/treadmill/ftms.py` `read_treadmill_data`, `src/treadmill/fitshow.py` `target_steps`, `MPH.kmh`, `START`, `STOP` -- to read those.
- `src/treadmill/window.py` -- `Window.__init__` (grid of 4 values, tests use `values[0..3]` by index), `refresh`, `reading_texts`, `Fitted`. Height limits in the tests: 720 simulated, 800 real; the real one has 8 px left.
- `src/treadmill/config.py` `load_speed_cap` -- the pattern: a separate loader, so that a bad setting cannot break `scan`. `src/treadmill/cli.py` `cmd_window`.
- `docs/hardware/captures/*.jsonl` -- real runs. The treadmill's `elapsed_s` counts only running seconds, sometimes 0 and then 2; distance is always 0. Good test input.
- `tests/test_panel.py` `Driven`, `FAST`; `tests/test_window.py` `Shown`, `APP`/`App` (whole processes). `test_panel.py:590` and `:991` assert that a run without a recording is refused; requirement 7 replaces that.

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/config.py`, `config.example.toml`, `.gitignore` -- `WorkoutSettings` and its loader: `[workouts] folder` (default `workouts`, `~` allowed), `[distance] kind` and `factor`; ignore `/workouts/` -- R5, R6
- [x] `src/treadmill/recording.py`, `src/treadmill/session.py` -- a file that is created and written in the background and can say what is wrong with it; a recorder on top of it; `launch` takes it as an option -- R7
- [x] `src/treadmill/workout.py` (new, no Qt) -- records in, CSV rows, totals and the three results out -- see Design Notes
- [x] `src/treadmill/panel.py` -- feed it, show its state in `View`, say path, results and totals when a run ends and when the owner has left
- [x] `src/treadmill/window.py` -- running time and distance of the workout, and the line about the log
- [x] `src/treadmill/cli.py` -- load the settings in `cmd_window` only, and pass them on
- [x] `tests/test_workout.py` (new), `tests/test_config.py`, `tests/test_recording.py`, `tests/test_panel.py`, `tests/test_window.py` -- every matrix row and criterion; tests write only under `tmp_path`
- [x] `README.md` -- the workout CSV: where, every column, every event, how to read the three goals, the settings; correct what is no longer true about recordings and exit code

**Acceptance Criteria:**
- Given a simulated workout of two runs through the window's own buttons, when the window is closed, then a test that reads only the CSV works out the share of speeds that took, each Stop's milliseconds, the workout's length, the number of lost connections and the distance, and these agree with the recordings and with what the window showed.
- Given any CSV, when it is read, then its header is the same, it has as many cells in each row as in the header, no cell begins like a formula, and name and every row say simulated or real.
- Given a run of 600 treadmill seconds with speed changes, when it ends, then the distance is the sum of set speed times running seconds to within 1%, and with a factor of 1.05 it is 1.05 times that in window and CSV, while the commands sent are the same bytes.
- Given the real captures, when their records are fed in, then running time agrees with the treadmill's clock to within 2 s and nothing raises.
- Given a disk that hangs, fails or is full, for CSV and recording alike, when the owner starts, changes speed and stops, then Stop's `since_stop_ms`, measured in the process, is below 500 and the commands are those of a healthy run.
- Given the app is killed with SIGKILL mid-run, when the CSV is read, then its last row is at most 2 s older than the kill.
- Given either window at its smallest size, when a log problem is shown, then it is readable, Stop stays the largest button, and the heights stay within 720 and 800 px.
- Given the terminal commands, when their existing tests run, then these pass unchanged.

## Implementation Notes

- New: `src/treadmill/workout.py` (`Workout`, the calculator; `WorkoutLog`, clock, lock and file) and, in `recording.py`, `BackgroundFile` and `BackgroundRecorder`. `session.launch` takes `background` in place of `complain`, which only the window used.
- The two tests that expected a window run without a recording to be refused now expect it to go on, as requirement 7 asks.
- Real captures: running time agrees with the treadmill's clock in all of them, except after the second start in `belt-test-2026-12-30-182126`. There the belt already ran, and the treadmill reported a countdown while its clock went on. A countdown adds nothing, so the test compares up to that start. A run never sends a second start to a running belt.
- `distance = "treadmill"` follows the same rules about countdown, Stop and gaps as the estimate.
- Start and Stop can also end as `interrupted`.
- The message area's minimum height went from 90 to 48 px, to make room for the line about the log.
- After the review, a test with 600 simulated treadmill seconds through the panel was added: criterion 8 speaks of a simulated run, and only the calculator had been tested with that length.
- Noted on 3.5: open a real CSV in Numbers and Excel, and how to work out the factor.

## Plan Change Log

## Review Triage Log

### 2026-12-31 — Review pass
- verdicts: 4 findings — high 0, medium 1, low 3, false 0, maybe-false 0
- findings:
  - `[medium]` `[patch]` a log problem told before the owner left is not explained at exit, and the CSV is named as if it were complete — confirmed: `_tell` said each problem once, and only what is said after leaving reaches the terminal; every problem that still exists is now said again before the final results, with tests that read only the farewell
  - `[low]` `[patch]` the factor is written with six digits but applied in full — confirmed: `:g`; the exact factor is written now, with a test
  - `[low]` `[reject]` results and durations use the Mac's adjustable clock — real only if that clock jumps by seconds during a run, and Stop's delay does not use it. The steady clock that Python offers on a Mac stands still during sleep, so a break with the lid closed would be missing from the workout's length; keeping both clocks adds complexity for a rare case
  - `[low]` `[patch]` the README promises Excel for every region — the owner's Mac uses a comma separator and a decimal point, so the format stays; the README now names the limit

## Design Notes

**Two parts in `workout.py`.** A calculator without clock, thread or file: it is given each record with its time and returns rows. Around it a log with a lock, which takes the time, makes the file at the first start and catches every exception of its own (then the log counts as incomplete). The panel calls the log outside its own lock where it can; the log never calls the panel.

**File name:** `workout-<YYYY-MM-DD-HHMMSS>-<simulated|real>.csv`, by the time of the first start.

**Columns:** `time` (local, `2026-12-31 22:43:08.123`, which Excel and Numbers read as a time), `workout_s`, `run`, `treadmill` (`simulated`/`real`), `event`, `state`, `set_speed_kmh`, `elapsed_s` (the treadmill's own), `running_s`, `distance_m` (both of the whole workout so far), `distance_kind` (`estimate`/`treadmill`/`none`), `distance_factor`, `command` (`start`/`speed`/`stop`), `command_speed_kmh` (as sent, after rounding to a step), `result`, `result_after_s`, `stop_delay_ms`, `detail`. Comma, dot decimals, UTF-8 with BOM (Excel needs it), one line per row: line breaks become spaces, and a text that begins with `=`, `+`, `-` or `@` gets an apostrophe. Kind and factor are in every row; old readings are not repeated in rows that are no readings.

**Events:** `workout-start`, `reading`, `command`, `result`, `state`, `message`, `run-start`, `run-end`, `workout-end`, and the other records under their own names with their fields in `detail`. Messages that only echo a frame (`-> `, `<- `) are left out: the command has its row. `workout-end` holds the totals and results in words; without it the app was killed.

**Run number:** each run begun since the workout's first counts, also one that never connected or started, as each has its own recording. The break belongs to the run before it.

**Results.** Speed: as in the matrix, comparing later readings with the speed sent. Judged when the next record comes, so it needs no timer. Start: `accepted` on countdown or running. Stop: `accepted` on stopping, ended or idle; how it was confirmed is in `run-end`. A command that cannot be written has its own `write-failed` row.

**Distance.** At each `2acd` reading in state `running`: seconds = increase of the treadmill's `elapsed_s` since the reading before (by the clock if the frame has none), times the set speed of this reading. Not the Mac's clock, because simulated seconds are shorter and the treadmill's clock counts only running time. Forget the reading before at a disconnect and at a new run. Keep the unmultiplied sum; the factor is applied on the way out.

**What the log says is wrong:** nothing, missing, incomplete, or "incomplete so far" while the oldest waiting item is over 2 s old. CSV and each recording of this opening are asked each time the view is made, which is cheap.

**Window.** Three columns in two rows instead of two: `values[4]` is the workout's running time, `values[5]` its distance, with the caption "Distance (estimate)", "Distance (treadmill)" or "Distance". Below the heading area or the notice, outside the stage, one fixed line for the log: the path, or the problem in a colour of its own, but not the yellow of the plug warning. Reasons are shortened there and complete in the messages. Its room comes from the message area's minimum height.

**Loader.** It also refuses unknown sections: `[workout]` instead of `[workouts]` must not silently mean the default. Only the window is affected.

## Verification

**Commands:** (independent)
- `uv run pytest -q tests/test_workout.py tests/test_config.py tests/test_recording.py tests/test_panel.py` -- expected: all pass
- `uv run pytest -q tests/test_window.py` -- expected: all pass
- `uv run pytest -q tests/test_cli.py tests/test_terminal.py tests/test_belt_test.py tests/test_fitshow_status.py` -- expected: all pass, test files unchanged
- `git diff --stat <baseline> -- src/treadmill/control.py src/treadmill/run.py src/treadmill/ble.py src/treadmill/terminal.py src/treadmill/belt_test.py` -- expected: empty
- `git status --short` after the tests -- expected: no stray `workouts/` or recordings

**Manual checks:**
- Render both windows offscreen at their smallest size, with and without a log problem, and look at them.

## Auto Run Result

Status: built

**Summary:** Each workout in the window leaves one CSV, from the first start until the window is closed, with an estimated distance, the three goals and every reading, command, result, state, message and disconnect. Folder, factor and kind of distance are set in `config.toml`. No logging problem, of the CSV or of a run's recording, can hold up or prevent a run. All 10 requirements are built. No real Bluetooth was used.

**Files changed:**
- `src/treadmill/workout.py` -- new: rows, results, running time and distance, and the log around them
- `src/treadmill/recording.py`, `src/treadmill/session.py` -- files that are created and written in the background, used for the window only
- `src/treadmill/panel.py`, `src/treadmill/window.py` -- feed and show it: total running time, distance, path, problems, results after each run
- `src/treadmill/config.py`, `src/treadmill/cli.py`, `config.example.toml`, `.gitignore` -- the settings and their checks
- `tests/test_workout.py` (new), `tests/test_config.py`, `tests/test_recording.py`, `tests/test_panel.py`, `tests/test_window.py` -- tests
- `README.md` -- columns, events, how to read the goals, settings
- the ticket tree -- a note for 3.5

**Review** (quick, as pinned): 4 findings. Patched: 0 high, 1 medium, 2 low. Deferred: none. Rejected: 1 low, the adjustable clock, with its reason in `## Review Triage Log`.

**Follow-up review recommended: false.** One medium entry was patched, and its tests read exactly what the owner sees at the end.

**Verification:** on the final code every test file passed, run in parts. The protected source files and the terminal commands' tests have no difference from the baseline, and the tests left no stray files. Both windows were rendered without a screen at their smallest size, with and without a log problem, and looked right: 684 px high simulated, 792 px real.

**Residual risks:**
- No CSV was opened in Numbers or Excel. Structure, encoding and time format were checked by tests only.
- The criterion about the real captures is met except after the second start in one of them; see `## Implementation Notes`.
- The estimate has not been compared with a measured distance (3.5).
- If the Mac's clock is set while a workout runs, lengths and results around that moment are off.
- At the smallest window size only about two lines of messages are visible.
