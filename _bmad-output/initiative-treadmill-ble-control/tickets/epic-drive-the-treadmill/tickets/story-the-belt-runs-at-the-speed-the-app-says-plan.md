---
title: 'The belt runs at the speed the app says'
type: bugfix # feature | bugfix | refactor | chore
ticket: '8' # the entry id from the ticket tree, or the story file's stem when the entry has no id; empty outside it
created: '2026-12-30'
status: done
baseline_revision: '33508cb9564ca87a4f192e09820a01ed739433ca' # the commit the work starts from, set before any code change
route: 'full' # oneshot | full — set by step-02
route_source: 'auto' # pinned | auto — set with route by step-02
risk: 'high' # low | medium | high — set by step-02; a CI process can read it to decide how much review the change gets
review: 'thorough' # none | quick | thorough — set by step-04
review_source: 'pinned' # pinned | auto — set with review by step-04
lenses_ran: [blind-hunter, edge-case-hunter, verification-gap, intent-alignment] # ids of the lenses launched, set by step-04
review_loop_iteration: 0 # incremented by step-04 before each review loopback
followup_review_recommended: false # set by step-04 at Finalize — true if the LLM decided another review pass is worthwhile
context:
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/story-the-belt-runs-at-the-speed-the-app-says.md'
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md'
  - '{project-root}/docs/hardware/fs-9f1b07.md'
warnings: [oversized] # optional: machine-readable warnings for orchestration, e.g. oversized, multiple-goals
deferred: [] # append-only machine-readable deferred review findings; each item carries summary/evidence and optional location/severity
---

<intent-contract>

## Intent

**Problem:** The treadmill counts in tenths of a mile per hour, on FitShow and in its FTMS readings, but its range answer is taken as km/h. So the belt runs 60% faster than asked, shown speeds are too low, and the 10 km/h cap is really 16.

**Approach:** Take the one known range answer as miles per hour and refuse a start on any other. Convert every speed sent, read, compared and capped, so that every km/h in the app is a real one. Move the lowest speed, the test speeds and the texts to match.

## Boundaries & Constraints

**Always:**
- All speeds the app takes, shows, compares, limits or puts in `speed_kmh`/`cap_kmh` are real km/h. Raw bytes in recordings stay raw.
- The cap is checked on the converted bytes at the one write point, `Controller._write`, and never exceeded: at most `3e`.
- 1 mile = 1.609344 km, defined once.
- Refusals name the slowest speed: 1.6 km/h (1 mile per hour).
- Tests and rehearsals use simulated treadmills only.

**Never:**
- Connect to the real treadmill or run anything with `--real` outside a test that fakes Bluetooth.
- Change how Stop is sent, repeated and confirmed (2.7), the typed confirmations, or what `scan` and `listen` do (including `gatt.py`).
- Change old recordings, `docs/hardware/fs-9f1b07.md`, or any ticket, epic, companion or deferred-work file.
- Remove pause and resume from the longer test (2.3), or build single-key control (2.3).
- Keep a km/h branch "in case": no treadmill that counts in km/h may start.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Every speed | 1.6 to 10.0 km/h in 0.1 steps, cap 10 | Simulated belt within 0.1 km/h; 1.6 sent as `0a`, 10.0 as `3e` | No error expected |
| At or above a cap | Every cap 1.7 to 10.0; request at or above it, or a raw set-speed frame up to `ff` at the write point | Byte converted to km/h never above the cap; owner told whenever the speed was lowered | No error expected |
| Too slow | Speed 1.5, or `max_kmh` 1.6 | "the slowest speed is 1.6 km/h (1 mile per hour)"; exit 1 | No connection, no recording, nothing sent |
| Known range | `50 02 64 0a 00` | Miles per hour; starts | No error expected |
| Other range | Any other highest, lowest or third byte, such as `3e 06 01`, `64 0a 01`, `5f 08 00`; or no answer | Says why; no start | Exit 1; only questions sent |
| Real recordings | `2acd` with speed `64 00` | "set to 1.6 km/h" | No error expected |
| Speed notice | `2ada` `05 64 00` | "now set to 1.6 km/h" | No error expected |
| Normal run | Any allowed speed held, reported in 0.01 mph | Not stopped as too fast | No error expected |
| Too fast | Reported speed, converted, more than 0.3 km/h above the one asked for, for 3 s | Stop; both speeds given in real km/h | Exit 1 |

</intent-contract>

## Code Map

- `src/treadmill/fitshow.py` -- `SpeedUnit`, `KMH`, `MPH` (`lowest` 6), `SpeedRange.unit` (guesses from bands). Only `MPH` with `lowest` 10 stays; `unit` becomes an exact match of all three bytes.
- `src/treadmill/ftms.py` -- `MIN_KMH`, `MIN_UNITS`, `speed_units`, `cap_units` (both raise `LimitError`); `read_treadmill_data` and `Monitor.feed` (`2acd`, and `2ada` `05`) take raw 0.01 mph for 0.01 km/h. Good home for the mile constant; `fitshow` can import it without a cycle.
- `src/treadmill/control.py` -- `set_speed`, `_check_command` (cap, lowering message, `asked_units`), `_check_start` (messages), `_on_speed`, `_too_fast` (0.01 real km/h once the reading is converted), `_asked_speed` starts at `MIN_UNITS`. The treadmill starts at 1.0 mph = 1.61 km/h.
- `src/treadmill/config.py` -- `load_speed_cap`; the cap message comes from `cap_units`.
- `src/treadmill/belt_test.py` -- `LONG_SPEED`, `LONG_SLOWER_SPEED`; `run`'s header.
- `src/treadmill/cli.py` -- `_CONDITIONS`, `SAFETY_CONDITIONS`, `LONG_SAFETY_CONDITIONS`, `STATUS_CONDITIONS`, `_confirm_real`, `DEFAULT_SPEED`, `SIMULATED`, `--speed` and `--simulate` help.
- `src/treadmill/simulator.py` -- `RANGES`, `unit=`, speeds in 0.01 km/h, `ftms.MIN_UNITS` as its start speed, `SimulatedFitShow`'s range.
- `src/treadmill/status_check.py` -- uses `SpeedRange.unit`; likely needs no change.
- `src/treadmill/recording.py` -- `replay` feeds `Monitor`; no change.
- `config.example.toml`, `README.md` -- limits, speeds, options, longer-test tables, raw-speed explanation.
- `docs/hardware/captures/belt-test-2026-12-30-*-real.jsonl` -- read-only evidence for the replay tests.

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/ftms.py`, `src/treadmill/fitshow.py` -- mile constant, limits (speed from 1.6, cap from 1.7), converted readings, exact range match, no `KMH` -- the root of the error.
- [x] `src/treadmill/simulator.py` -- behave as the real one: range `64 0a 00`, speeds kept and reported in 0.01 mph, start at 1.0 mph; drop the `unit` option -- otherwise the rehearsal proves nothing.
- [x] `src/treadmill/control.py` -- cap, lowering message, start refusal and too-fast watch in real km/h -- safety core.
- [x] `src/treadmill/belt_test.py`, `src/treadmill/cli.py` -- default 1.6; longer test 2.4, 2.4, 2.0; remove `--simulate mph` (now the normal case); safety texts per Design Notes.
- [x] `config.example.toml`, `README.md` -- match the new behaviour, including both tables of the longer test and `2acd` in 0.01 mph.
- [x] `tests/` -- every matrix row, plus the criteria below; adapt old tests to the new unit without weakening what they check. Convert independently in tests (a literal 1.609344), not with the app's own function.

**Acceptance Criteria:**
- Given the real recordings of 2026-12-30, when they are replayed through `recording.replay` and through `Controller.on_data`, then the set speed is shown as 1.6 km/h where the bytes say `64 00`, and never as 1.0.
- Given a new recording, when it is read, then notifications hold the raw bytes and the `unit` and `end` entries name `mph`.
- Given `belt-test` and `belt-test --long` without a speed, when they run on the simulated treadmill, then they send `0a`, and `0f`, `0f`, `0c`, end with exit 0 and are not stopped as too fast.
- Given a real run (short or longer) or the real status check, when the conditions are shown, then speeds are real km/h and nothing says that the plug, the range question, a change of speed, pause or resume was never tried.
- Given the full test suite, when it runs, then it passes, and the tests of Stop from 2.7 change only in speed values.

## Implementation Notes

- Implemented by a subagent as planned, with no deviation. `KMH`, the simulator's `unit` option and `--simulate mph` are gone.
- Both DW-7 (plug sentence) and DW-8 (range question sentence) in the deferred-work ledger are fixed by this change; the ledger itself was not edited.
- The simulator still obeys pause, unlike the real treadmill; 2.3 removes pause.

## Plan Change Log

## Review Triage Log

### 2026-12-30 — Review pass
- verdicts: 30 findings — high 0, medium 0, low 20, false 10, maybe-false 0
- findings:
  - Blind hunter
  - `[low]` `[patch]` The real-run prompt shows min(request, cap), not the speed sent — cap 1.7 said 1.7 and sent 1.61; `_confirm_real` now works out the step that is sent.
  - `[low]` `[reject]` The run header has the same mismatch — "up to 2 km/h" stays a true upper bound under a cap of 2, and the short header gives the request; repeating the calculation there is not worth it.
  - `[low]` `[patch]` The cap is rounded down twice, so "the fastest step not above" is wrong for 1.78 — README and config.example.toml now say that it is first rounded down to 0.1.
  - `[low]` `[patch]` The refusal of a cap of 1.6 contradicts itself — it now says that 1 mile per hour is slightly more than 1.6 km/h.
  - `[low]` `[reject]` A low cap makes the longer test's speeds equal — true before this change too, each lowering is told, and the fix adds a new check.
  - `[low]` `[reject]` Simulated recordings from before this change replay too high — `replay` has no command, and versioning recordings is more than this is worth; real ones replay correctly, as required.
  - `[low]` `[reject]` Readings are converted before the unit is known — only matters on another treadmill, where start is refused anyway; the fix adds state.
  - `[false]` `[reject]` Nothing says that higher speeds rest on an unchecked scale — README and the real-run prompt both say that the speed was measured only at the slowest one.
  - `[low]` `[reject]` `listen` labels its range km/h — out of scope: the ticket forbids changing `listen`; the README explains it.
  - `[false]` `[reject]` The `ftms.py` docstring does not name the exception to ftms-bytes.md — it does, and the companion's speed row says miles per hour as well.
  - `[false]` `[reject]` The accuracy tests are looser than 0.08 — the sweep also requires the nearest step, found by brute force, and 0.1 is the ticket's criterion.
  - `[low]` `[reject]` The "untried" check in the tests is brittle — it can only fail loudly on a new sentence; other checks name the exact texts.
  - `[low]` `[patch]` Lowering a request equal to the cap is not documented — added to README and config.example.toml.
  - `[false]` `[reject]` `--simulate mph` was removed without explanation — argparse lists the valid choices, and the README says that the treadmill counts in miles per hour.
  - `[low]` `[patch]` Overlong lines after insertions — re-wrapped.
  - Edge-case hunter
  - `[low]` `[reject]` The simulator's start while running does not reset the speed — out of scope: only resume does this, and the ticket leaves pause and resume to 2.3.
  - `[false]` `[reject]` A raw speed of 1 to 3 shows as "0.0 km/h" — the treadmill is set in steps of 10 raw units, so no such report has been shown.
  - `[low]` `[patch]` The prompt's speed is not a treadmill step — same as the first row.
  - `[low]` `[patch]` A request equal to the cap can be more than 0.08 km/h off — same documentation fix as above.
  - `[low]` `[patch]` README's "real km/h everywhere" is contradicted by `listen` — the exception is named there.
  - Verification gap
  - `[low]` `[patch]` No test reaches the "steps of 0.1 km/h" refusal any more — 2.25 replaces 1.25, and the message is asserted.
  - `[low]` `[patch]` The test of "the speed that will be sent" pins one that is not — it now covers caps 5 and 5.4 with the speed sent.
  - `[low]` `[patch]` The simulator's distance conversion is not tested — test added.
  - Intent alignment
  - `[false]` `[reject]` 10.0 at a cap of 10.0 sends 9.98 without "lowered" — the cap lowers nothing, `3e` is the nearest step, and the command line shows 9.98.
  - `[low]` `[patch]` Prompt and header show the request limited to the cap — the prompt is fixed as in the first row.
  - `[low]` `[reject]` `listen` still says km/h — out of scope by the ticket's Boundaries.
  - `[false]` `[reject]` Old recordings keep "km/h" unit entries — the ticket forbids changing them.
  - `[false]` `[reject]` The speed sweep uses the simulator mode that jumps to the set speed — that is how the real one reports; the accelerating belt is covered at other speeds.
  - `[false]` `[reject]` The cap sweeps call `_check_command` directly — it is on the only path to the link, and full-path tests cover requests and a raw `ff`.
  - `[false]` `[reject]` Replay is not something the owner can run — no such command exists; the display code is tested with the recorded bytes.

## Design Notes

**Unit.** Keep `SpeedUnit` with the single value `MPH`: `Controller.unit` and the recordings already use it, and None still means "do not start". A step is 0.1609344 km/h, so the nearest step is at most 0.08 km/h off.

**Lowering.** For any request above the cap, the nearest step is also above it, so lowering is always told. Say the speed that was asked for when it is known: "Speed lowered from 12 to 9.98 km/h: the cap is 10 km/h." For a raw frame, say its converted speed. At the cap itself the nearest step can be just above it (cap and request 5.4: step 34 is 5.47), and is then lowered and told too.

**Display.** Reported speeds have one decimal ("1.6 km/h"); commands keep two and name the treadmill's own unit ("set speed 1.61 km/h, 1 mph").

**Simulator.** Keep `speed` and `target` in 0.01 mph, the treadmill's own unit, so data frames and most tests keep their raw values.

**Safety texts.** Known from the second sitting (docs/hardware/fs-9f1b07.md): the plug stopped the moving belt; the range question was answered; a change of speed worked; pause was ignored and the belt ran on; start sent to a running belt set it back to its slowest speed. Never tried: Stop during the start countdown. The belt's real speed was measured only at the slowest one. In the longer test, do not promise that the belt stands still at "pause": say that it ignored pause and runs on, and to stay off until the test says it is complete. Keep: beside the belt, plug within reach, the app cannot notice a belt that is too fast, the belt runs on when Bluetooth drops, Stop may not work.

## Verification

**Commands:** run the three pytest jobs at the same time; the whole suite takes about 1 minute that way instead of 2.
- `uv run pytest -q tests/test_control.py & uv run pytest -q tests/test_belt_test.py & uv run pytest -q tests --ignore=tests/test_control.py --ignore=tests/test_belt_test.py & wait` -- expected: all three pass
- `uv run treadmill belt-test --hold 5 --recordings <temp dir>` -- expected: `02 53 02 0a 00 5b 03` sent, 1.6 km/h shown, exit 0
- `uv run treadmill belt-test --long --recordings <temp dir>` (about 100 s; run it beside the others) -- expected: 2.4, 2.4, 2.0 km/h, exit 0
- `uv run treadmill belt-test --speed 1.5` -- expected: names 1.6 km/h (1 mile per hour), nothing sent, exit 1
- `git diff --stat <baseline> -- docs/hardware src/treadmill/gatt.py` -- expected: empty

## Auto Run Result

Status: built

**Summary:** Every speed the app sends, shows, compares and limits is now a real km/h. The treadmill's known range answer (`50 02 64 0a 00`) means miles per hour, and any other answer, or none, prevents a start. The highest byte that can be written is `3e` (9.98 km/h).

**Files changed:**
- `src/treadmill/ftms.py` -- mile constant, limits from 1.6 (speed) and 1.7 (cap), converted readings
- `src/treadmill/fitshow.py` -- only the exact known range has a unit; no km/h unit
- `src/treadmill/control.py` -- cap, lowering message, start refusal and too-fast watch in real km/h
- `src/treadmill/simulator.py` -- counts in mph, as the real one
- `src/treadmill/belt_test.py`, `src/treadmill/cli.py` -- new test speeds, safety texts, the prompt shows the speed that is sent
- `README.md`, `config.example.toml` -- matching documentation
- `tests/` -- new unit throughout, every speed and cap, other ranges, the real recordings

**Review:** 30 findings. 12 findings patched as 7 entries (all low), 0 deferred. 18 findings rejected, each with its reason in the Review Triage Log.

**Follow-up review recommended:** false (patched: high 0, medium 0, low 7).

**Verification:** full suite 633 passed; simulated short test sent `0a`, longer test `0f`, `0f`, `0c`, both exit 0; `--speed 1.5` refused with exit 1; `docs/hardware` and `gatt.py` unchanged. Nothing connected to the real treadmill.

**Residual risks:**
- The factor was measured only at the slowest speed. Before anyone walks on the belt, 2.2 times 10 passes of the tape at 1.6 and at 3.2 km/h.
- `listen` still labels the treadmill's range as km/h, because this ticket must not change it.
