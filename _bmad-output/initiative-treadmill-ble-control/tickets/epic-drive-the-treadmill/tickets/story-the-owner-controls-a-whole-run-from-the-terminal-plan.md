---
title: 'The owner controls a whole run from the terminal'
type: feature
ticket: '3'
created: '2026-12-31'
status: done
baseline_revision: '7709ce81c5a8c67eda99854aaa5c4304921eb68f'
route: 'full'
route_source: 'auto'
risk: 'high'
review: thorough
review_source: pinned
lenses_ran: [blind-hunter, edge-case-hunter, verification-gap, intent-alignment]
review_loop_iteration: 0
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/story-the-owner-controls-a-whole-run-from-the-terminal.md'
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md'
warnings: ['oversized']
deferred:
  - summary: >-
      When the terminal is closed and the treadmill then stays on "stopping", the app never ends by itself.
    evidence: |-
      After SIGHUP or the end of input nobody can press the standstill key, and Stop is followed until the connection drops.
      The process keeps the Bluetooth connection (the treadmill accepts only one) and keeps the Mac awake until the plug is pulled or the process is killed with SIGKILL.
      The endless wait is from 2.7; ending without a confirmation needs a decision by the owner.
    location: >-
      src/treadmill/session.py, _keys; src/treadmill/control.py, Controller._stop
    severity: medium
---

<intent-contract>

## Intent

**Problem:** The only way to move the belt is the belt test's fixed script. The owner cannot drive a run, early speeds are lost in the countdown, and a treadmill that stays on "stopping" traps the app.

**Approach:** Add `treadmill run`: single keys for start, faster, slower and Stop, with live readings, on the existing `Controller` write point. Speeds wait for "running" and are retried; pause and resume disappear; the Mac stays awake; the owner can confirm a standstill by key, also in the belt tests. All 12 requirements of the story file apply as written.

## Boundaries & Constraints

**Always:**
- Every write goes through `Controller._write`; cap and refusals are enforced there. Stop overtakes everything and is written within 500 ms of the action, timed when the key or signal arrives, not when the event loop gets to it.
- Any way out after start was sent (signal, error, closed terminal or end of input) sends Stop first; unconfirmed means "pull the plug".
- The speed shown is called the one the treadmill is set to.
- The run logic has no terminal or Bluetooth dependency, because Epic 3 puts a window on it.

**Never:**
- Connect to the real treadmill or use real Bluetooth, in the build or a test (epic C4). Never run anything with `--real`.
- Change the cap, the mph conversion, the range check before start, the refusal of bad speeds, how Stop is repeated and confirmed (`_accepted`, `_follow`, `_stop_again`), the text `the belt may move`, `scan` or `listen`.
- Reconnecting (ticket 2.4), window and CSV log (Epic 3), incline, other command bytes. Do not edit ticket files, `tickets.toml`, `deferred-work.md` or `docs/hardware/`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Whole run | start, faster, slower, Stop keys | START, speeds, STOP written in that order; each shown as taken over; exit 0 | — |
| Speed limits | faster at the cap, slower at 1.6 | nothing sent; the app says why | — |
| Early speed | two speeds before "running" | only the latest is sent, once running is reported | Stop first: never sent, and the owner is told |
| Speed not taken | not the reported set speed 2 s after a write, or shown and then dropped within them | sent again, 3 times in all, each failure shown | after the third: clear warning, run goes on, Stop works |
| Speed write fails | write raises or hangs | same retry; the run does not end | same |
| Newer speed or Stop during a retry | key press | the old speed is never written again | — |
| Lower speed ignored | belt stays at the old, higher speed | no "too fast" Stop because of it | a speed above both the old and the new one still stops the run |
| Start not allowed | countdown, running, stopping, no state, or start already sent | no START; the app says why and stays | — |
| Stop before start | connected, any reported state | STOP written, then confirmed as usual | before the channels are subscribed: ends, nothing sent |
| Stuck "stopping" | 5 s after Stop | says it is not confirmed, plug if the belt moves, and the key to press | key: ends, no further write of any kind, exit 1 |
| That key at any other time | press | does nothing | — |
| Other keys | arrows, Alt+letter, unknown bytes | nothing | Space inside such input still means Stop |
| Terminal gone | SIGHUP or end of input | Stop | — |

</intent-contract>

## Code Map

- `src/treadmill/control.py` -- `Controller`. Reuse `_until`/`_notify`, `_deliver`, `_sends`, `unless_ended`, `finish`, `request_stop`. `_send` ends the run on a failed write: keep that for start and the belt tests. `owner_stop` sends nothing before start: keep that for the belt tests. `_check_command` allows PAUSE and a second START (resume): remove both. `_speed_asked`/`_check_too_fast`: the reference drops as soon as a lower speed is written. `_advise_the_plug` fires 5 s after Stop, then every 5 s. `named_state` is only the FitShow state, polled once a second.
- `src/treadmill/belt_test.py` -- `run_test` (connect, drive, `finish`, report, close, `end` entry), `_prepare`, `_close`, `_stop_on_signals`, `_report`, `_short_test`, `_long_test`, `run`. The lifecycle is what `run` needs too.
- `src/treadmill/fitshow.py` -- `PAUSE` goes; the state `PAUSED` stays (somebody else may pause).
- `src/treadmill/simulator.py` -- `SimulatedTreadmill`; its defaults are used by hundreds of tests, so new behaviour is opt-in.
- `src/treadmill/recording.py` -- `Recorder`, `BackgroundWriter` (printing on its own thread), `replay`.
- `src/treadmill/cli.py` -- `SIMULATED`, `_CONDITIONS`, `_confirm_real`, `_pick_real`, `cmd_belt_test`, `build_parser`.
- `tests/test_control.py` (`Rig`, `scenario`, `FAST`), `tests/test_belt_test.py` (`rehearse`, `signal_when`, `real`, `quick_cli`; they patch `belt_test.Controller` and `belt_test._print`).
- `docs/hardware/captures/belt-test-2026-12-3*-real.jsonl` -- replay sources, read-only.

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/control.py`, `src/treadmill/fitshow.py` -- no pause or resume; a second START is refused at the write point; one speed attempt whose failure does not end the run; too-fast reference as in Design Notes; standstill confirmed by the owner; merged state name; `disconnect` entry on a drop.
- [x] `src/treadmill/session.py` (new), `src/treadmill/belt_test.py` -- move the shared lifecycle there and let both commands use it; short test waits for "running" before its speed (timeout, about 15 s, ends it with Stop and exit 1); long test is start, 2.4, 2.4, 2.0, Stop (5 steps, its early 2.4 stays deliberate) -- one lifecycle, one set of guarantees.
- [x] `src/treadmill/session.py` -- signals wake the event loop through `signal.set_wakeup_fd`, keeping the timestamp taken in the handler -- a signal handled by another thread is otherwise noticed only at the next event (`test_ctrl_c_while_connecting_sends_nothing`).
- [x] `src/treadmill/session.py` -- keep the Mac awake from connecting to the end with `caffeinate -i -w <pid>` in its own session (`start_new_session=True`, or Ctrl-C kills it before Stop is confirmed); end it afterwards; if it cannot run, warn and go on.
- [x] `src/treadmill/run.py` (new) -- the run without a terminal: start, faster, slower, stop, confirm, readings, and the loop that holds, sends and retries the latest speed.
- [x] `src/treadmill/terminal.py` (new) -- keyboard (cbreak, restored on every way out, type-ahead discarded, read on its own thread with a timestamp) and a status line that messages do not garble.
- [x] `src/treadmill/simulator.py` -- opt-in behaviour of the real one: START answered `53 01 03`, a speed sent in the countdown shown for a tick and then dropped, running and stopping frames with speed and elapsed time, idle after one Stop, distance 0; and "stopping" without end.
- [x] `src/treadmill/recording.py` -- `speed_changes(entries)`: per speed command, whether that speed was reported within 5 s and kept until the next command.
- [x] `src/treadmill/cli.py` -- `run` with `--simulate`, `--recordings`, `--real`, `--name`, `--index`; like the real one by default; `stays-stopping` also for `belt-test`; needs a terminal; the same typed confirmation with its own conditions; pause texts removed.
- [x] `tests/` -- cover every matrix row and criterion, the key path through a pseudo-terminal in a separate process included; stub `caffeinate` in `conftest.py` except in its own test; adapt tests of removed behaviour, and weaken none about Stop.
- [x] `README.md` -- the run, its keys, retries, standstill key, staying awake, exit codes; the 5-step longer test; no pause.

**Acceptance Criteria:**
- Given the recordings of 2026-12-30 and 2026-12-31, when they are replayed, then the state is named at the hardware record's times: countdown right after start, running about 3 s later, idle 0.8 to 1 s after a single Stop (that is `2ad3` `00 01`; the polled state follows later), ended 1.2 s after Stop at 17:10, and "stopping" to the end on 2026-12-31 10:01.
- Given the recording of 2026-12-30 18:21, when `speed_changes` reads it, then the first 2.0 was not kept, and the second 2.0 and the 1.5 were reported within 5 s and kept.
- Given a run or belt test with nothing else going on, when Ctrl-C reaches any thread of the process, then Stop is written within 500 ms.
- Given a run in progress, when `pmset -g assertions` is read, then it names the app's `caffeinate`; and after the run it does not.
- Given a stop the owner confirmed, when the recording is read, then `end` says that the owner and not the treadmill confirmed it.

## Implementation Notes

- New modules: `session.py` (lifecycle shared by run and belt tests), `run.py` (the run without a terminal), `terminal.py` (keys, status line). `belt_test.py` keeps only what is specific to the tests.
- Space and the end of input also stop a belt test at a terminal, because both commands share the key handling. Option+Space counts as Space.
- Without a keyboard no standstill key is offered, and the advice on "stopping" stays the unconditional one.
- A closed terminal gives exit code 120 instead of 0: Python cannot flush its output. Stop is sent and confirmed and the recording is complete.
- `test_stop_repeated_while_stopping_restarts_it_as_in_the_capture` was flaky before this change (3 of 25 on the old code, as the implementer measured) and was fixed.
- A note for ticket 2.4 (reconnecting) was added with `tickets.py note`: after a reconnect to a running belt, speed keys are refused, because this app sent no start on that connection.
- By this change the ledger entries DW-2 (Mac asleep), DW-4 (our own pause) and DW-5 (start sent again) look settled; the ledger itself was not edited.

## Plan Change Log

## Review Triage Log

### 2026-12-31 — Review pass
- verdicts: 46 findings — high 3, medium 15, low 18, false 10, maybe-false 0
- findings:
  - Blind Hunter
    - `[false]` `[reject]` Presses count from the last request, not from a speed changed at the console — the hardware record says there is no console and only one Bluetooth connection, so nobody else can change it.
    - `[medium]` `[patch]` A speed that was given up still raises the too-fast limit — reproduced (5.6 with the belt at 1.6); the reference now falls to the reported set speed when a try fails.
    - `[low]` `[patch]` A key in the instant after the third try has its base reset — `wanted()` is checked again before giving up.
    - `[high]` `[patch]` A held key drives the request to the cap in about 2 s — terminals repeat held keys; the same letter within 0.15 s no longer counts, never Space.
    - `[low]` `[reject]` An outdated "running" still opens the gate — only when `fff1` goes silent while `2acd` goes on, never seen; the speed is the owner's own and is checked against the reports. Needs another guard.
    - `[medium]` `[patch]` The standstill key stays on screen when it no longer works — withdrawn when acceptance is lost.
    - `[low]` `[reject]` `Screen.write` has no fallback to stderr — a run needs a terminal, so when stdout fails stderr is normally gone too; the recording keeps the outcome.
    - `[low]` `[patch]` The terminal can keep its changed mode when the pipe or thread fails — covered by the same try and restore.
    - `[low]` `[reject]` End of input followed by SIGHUP asks for Stop twice — the second is only written when the first was not accepted, as decided in 2.7 for every repeated press.
    - `[low]` `[reject]` `caffeinate` is checked once — it only ends later if somebody kills it; watching it needs more code than that is worth.
    - `[low]` `[patch]` `CannotBegin` says that no command was sent — docstring corrected.
    - `[low]` `[patch]` Comment "Stop is always written" is wrong for errors before start — comment and README corrected.
    - `[false]` `[reject]` Key presses and decisions are not recorded — criterion 11 lists what the recording must hold, and all of that is there.
    - `[false]` `[reject]` `speed_changes` makes replaced speeds look dropped, and assumes mph — it says "until the next command", which is what happened; without the mph range answer nothing starts.
    - `[low]` `[patch]` Two test combinations ran nothing — all six now run.
    - `[medium]` `[patch]` Slow start, Space in a belt test and exact exit codes are untested — tests added.
    - `[low]` `[reject]` The belt test does not show that Space stops it — it shows Ctrl-C, which works; Space is an extra, described in the README.
  - Edge Case Hunter
    - `[high]` `[patch]` A speed key on a belt that runs from an earlier connection ends the run without Stop — reproduced; the key is refused with the reason, and speeds need this app's start.
    - `[false]` `[reject]` Speed changed at the console — there is no console, see above.
    - `[medium]` `[patch]` Given-up speed keeps the too-fast limit up — see above.
    - `[medium]` `[defer]` Closed terminal and endless "stopping": the app never ends — the endless wait is from 2.7; needs a decision.
    - `[medium]` `[patch]` Outdated standstill offer — see above.
    - `[low]` `[reject]` The range question is not asked again after three tries — always answered in about 0.1 s so far; the app says why it cannot start, and a new run asks again.
    - `[low]` `[reject]` Outdated "running" — see above.
    - `[low]` `[reject]` `caffeinate` checked once — see above.
    - `[low]` `[patch]` Terminal mode after a failed pipe or thread — see above.
    - `[low]` `[reject]` Leftovers on screen after narrowing the window — cosmetic, and needs row counting.
    - `[high]` `[patch]` Claim "a failed attempt does not end the run" is broken before start — same cause as the first of this lens.
    - `[low]` `[patch]` Claim "restored on every way out" — same cause as the pipe or thread failure.
  - Verification Gap Reviewer
    - `[medium]` `[patch]` Nothing shows that a run keeps the Mac awake — test added; also checked by process ID with `pmset`.
    - `[medium]` `[patch]` End of input without a signal is untested — test added.
    - `[medium]` `[patch]` A keyboard that cannot be opened is untested — test added.
    - `[medium]` `[patch]` The configured cap is untested for `run` — tests added.
    - `[medium]` `[patch]` The slow start is untested — test added.
    - `[medium]` `[patch]` A key's own time reaching the recording is untested — test added.
    - `[low]` `[patch]` Two test combinations ran nothing — see above.
  - Intent Alignment Auditor
    - `[medium]` `[patch]` Staying awake is not exercised through a run — see above.
    - `[medium]` `[patch]` No belt test at 3.2 km/h on a treadmill that drops early speeds — test added.
    - `[low]` `[reject]` The standstill key is not tested with `--long` — same code path as the short test; a real-time test would take about a minute.
    - `[false]` `[reject]` Retries and waiting speeds are tested on `Run`, not through the terminal — the pseudo-terminal tests cover the key path that feeds the same methods.
    - `[false]` `[reject]` Leaving by an error is tested by an injected fault — there is no other way to cause one.
    - `[medium]` `[patch]` State names are asserted for 7 of 12 recordings — all 12 now.
    - `[false]` `[reject]` A retried speed has no single entry that answers "within 5 s" — every try and report has its time, so the recording does answer it.
    - `[false]` `[reject]` Presses that lead to no write are not recorded — not required, see above.
    - `[false]` `[reject]` Behaviour is tested with shortened times — the default times are asserted, the 5 s in `test_the_approved_limits_are_the_defaults`.
    - `[false]` `[reject]` The owner's real run is not part of the change — the ticket places it after the build.

### 2026-12-31 — Review pass (follow-up)
- verdicts: 56 findings — high 0, medium 7, low 23, false 26, maybe-false 0
- findings:
  - Blind Hunter
    - `[medium]` `[patch]` Stop before start on a treadmill still "stopping" may start the belt — reproduced on the simulator. Criterion 5 and the matrix row "any reported state" require the write, so it stays; the app now warns and names the way out without Stop (the plug). Tests added for both ways.
    - `[low]` `[reject]` "Waits" is untrue when the belt was not started by this app — only when a speed key is pressed while still connecting to a running belt (reproduced); nothing is sent, and the app says that start is not possible. Needs another branch.
    - `[false]` `[reject]` Speeds asked for before start add up unseen — epic R6 has them held, every press says the speed that waits, and the status line shows it.
    - `[low]` `[patch]` "Start was already sent" can be untrue — now "You already asked for a start".
    - `[low]` `[reject]` carried: an outdated "running" still opens the gate — only when `fff1` goes silent while `2acd` goes on, never seen; needs another guard.
    - `[low]` `[patch]` The Stop hint is cut off at 80 columns — 81 characters with a waiting speed in the countdown; `Space STOP` now comes first.
    - `[low]` `[reject]` carried: `Screen.write` has no fallback to stderr — a run needs a terminal, so stderr is normally gone too.
    - `[low]` `[patch]` "Nothing moves before you press the start key" is too strong — now "This app does not start the belt before …".
    - `[low]` `[patch]` Exit code 120 is not documented — added to the README.
    - `[low]` `[patch]` The README does not say that the app runs on after a closed terminal and endless "stopping" — added, with the ways out; the behaviour itself stays deferred.
    - `[low]` `[reject]` carried: `caffeinate` is checked once — it only ends later if somebody kills it.
    - `[false]` `[reject]` carried: `speed_changes` assumes mph — without the mph range answer nothing starts.
    - `[false]` `[reject]` `speed_changes` can credit an older report when the same speed is sent again — the treadmill does report that speed as set then, which is what criterion 11 asks.
    - `[false]` `[reject]` `speed_changes` has no command — criterion 11 asks that the recording suffices, and it does.
  - Edge Case Hunter
    - `[false]` `[reject]` carried: speed changed at the treadmill's panel — there is no console.
    - `[low]` `[reject]` carried: the range question is not asked again after three tries — always answered in about 0.1 s so far; a new run asks again.
    - `[low]` `[reject]` carried: outdated "running" — see above.
    - `[low]` `[reject]` `y` pressed just before the repeated advice can be dropped — the window is the few milliseconds until the event loop handles the key, and pressing again works; needs a guard.
    - `[low]` `[reject]` carried: no fallback to stderr — see above.
    - `[low]` `[reject]` Option+Shift+P and similar swallow letters typed less than 1 s apart — unlikely, ends after a 1 s pause, and Space always works; needs more state.
    - `[low]` `[reject]` A simulated belt test started with `&` is suspended by the terminal — before it connects, and `--real` cannot get there because it asks for typed text; needs a guard.
    - `[low]` `[reject]` carried: leftovers after narrowing the window — cosmetic.
    - `[low]` `[reject]` carried: `caffeinate` checked once — see above.
  - Verification Gap Reviewer
    - `[medium]` `[patch]` A superseded hanging write may vanish from the recording as a failure — assertion added.
    - `[medium]` `[patch]` The time limit on unfinished escape sequences is untested — test added for three kinds.
    - `[low]` `[patch]` Nothing shows that the status line is removed at the end — the whole-run test now checks how the output ends.
    - `[medium]` `[patch]` A belt test whose keyboard cannot be opened is untested — test added, for a confirmed and an unconfirmed Stop.
    - `[low]` `[patch]` The name `run-…` of the recording is untested — assertion added.
    - `[low]` `[patch]` README: "exit code 1" for `unclear-unit` and `no-unit` is wrong for a run — corrected.
  - Intent Alignment Auditor
    - `[low]` `[reject]` Two presses of a key within 0.15 s count once — the price of the filter for held keys, documented; the lower speed is the safe side for `u`.
    - `[false]` `[reject]` Quick presses supersede each other, and keys read together with Space are dropped — criteria 5 and 7 ask for that.
    - `[false]` `[reject]` The treadmill gets the nearest 0.1 mph — the conversion of 2.8, which must not change.
    - `[false]` `[reject]` Ctrl-Z, Ctrl-\ and Option+Space mean Stop — documented, and on the safe side.
    - `[false]` `[reject]` The shown state name and the gates use different sources — by design: only the FitShow state opens a gate.
    - `[false]` `[reject]` Stop while subscribing writes nothing — the matrix settles it: before the channels are subscribed the app ends and sends nothing.
    - `[false]` `[reject]` A further Stop is not written while one is accepted — the behaviour of 2.7, which must not change.
    - `[medium]` `[defer]` carried: closed terminal and endless "stopping" — already in `deferred`.
    - `[false]` `[reject]` "Took over" is said before the 2 s are over — by design; a speed that is dropped later is reported as a failed try.
    - `[false]` `[reject]` carried: presses without a write are not recorded — not required.
    - `[false]` `[reject]` `speed_changes` judges each command up to the next one, retries included — it says so, and the recording holds every report.
    - `[false]` `[reject]` The "too fast" reference changed — needed so that a lower speed the treadmill ignores does not end the run (matrix).
    - `[false]` `[reject]` Space also stops belt tests — more ways to Stop, documented.
    - `[false]` `[reject]` The short belt test fails without "running" within 15 s — follows from waiting for running (criterion 4).
    - `[false]` `[reject]` The Mac also stays awake during belt tests — the same need for Stop there.
    - `[false]` `[reject]` Speed limits are tested on `Run` only — the terminal tests cover the keys that feed the same methods.
    - `[false]` `[reject]` Elapsed time and distance are tested on `status_line` and `readings` only — the terminal prints that line unchanged; distance is 0 on the real treadmill as well.
    - `[false]` `[reject]` The recording of 10:01 is asserted by order, not time — it never leaves "stopping", which is what is asserted.
    - `[false]` `[reject]` "Only the latest" and the 3.2 km/h test do not start from the command line — the same `Run` and `belt_test.run` as there.
    - `[medium]` `[patch]` The time of Stop during the countdown is not asserted at the terminal — assertion added (under 500 ms).
    - `[medium]` `[defer]` carried: closed terminal with an unconfirmed Stop is untested — part of the deferred item.
    - `[false]` `[reject]` carried: retries and refusals are tested on `Run`, with shortened times — the default times are asserted.
    - `[false]` `[reject]` No pause is tested through the help, the constant and the write point — these are all the places.
    - `[false]` `[reject]` Staying awake is tested without outlasting a sleep setting — `pmset` names the assertion that prevents it, checked again in a real process.
    - `[low]` `[patch]` `speed_changes` is never tested on a run's own recording — the whole-run test now does.
    - `[low]` `[reject]` carried: the standstill key is not tested with `--long` — same code path.
    - `[false]` `[reject]` `run --real` is not joined to `BleakLink` in a test — constraint C4 forbids the build to go further.

## Design Notes

- **Keys:** `s` start, `u` faster, `d` slower, Space Stop, `y` "the belt stands still"; upper case counts too. Letters need no Shift on any layout. Drop whole escape sequences and Alt+letter, so none of their bytes acts as a key. Stop acts directly in the callback; the other keys may queue.
- **Speed asked for:** starts at 1.6 and moves by 0.2 within 1.6 and the cap. Before start it is held too (epic R6) and shown as waiting. After a third failure it goes back to the reported set speed, so the next key press counts from what the belt is set to.
- **Taken over:** say so at the first matching report, but watch the full 2 s: the real treadmill showed a dropped speed for one second. Compare in the treadmill's own steps. Use the 2 s for the write timeout as well.
- **Running** means the FitShow state `03`; only that opens the gate.
- **Too fast (run only):** the reference is the highest of the last speed taken over and those written since; it falls to the new speed once that is taken over.
- **State name:** a source renames the state only when what it reports changes, and "stopping" from `2ad3` or `2ada` does not replace a FitShow resting state. This is for display and recording only; Stop goes on using `Controller.state`.
- **Standstill key:** offered only once the 5 s are over, Stop was accepted and the latest state is "stopping"; withdrawn when any other state or a new start is reported. In that case the advice is conditional ("if the belt moves"). It ends the poller, any write under way and `_stop`. Without a keyboard no key is offered.
- **Run output:** raw answers and notifications go only to the recording; belt tests still print them.
- **Stop before start** in a run uses `request_stop`: the treadmill may still be running from an earlier connection.

## Verification

**Commands** (start the parts at the same time, in one call; the whole suite takes over 2 minutes in one piece):
- `uv run pytest -q tests/test_control.py` -- expected: all pass
- `uv run pytest -q tests/test_belt_test.py` -- expected: all pass
- `uv run pytest -q --ignore=tests/test_control.py --ignore=tests/test_belt_test.py` -- expected: all pass
- `for i in $(seq 20); do uv run pytest -q tests/test_belt_test.py -k ctrl_c_while_connecting || break; done` -- expected: 20 passes

**Manual checks:**
- Drive `uv run treadmill run` (simulated) through a pseudo-terminal: start, two speeds in the countdown, faster, slower, Stop; then `--simulate stays-stopping` with the standstill key. Read the screen output and the recording, and check `pmset -g assertions` during and after.

## Auto Run Result

Status: built

**Summary:** `treadmill run` drives a whole run with single keys on a treadmill, simulated by default: `s` start, `u` faster, `d` slower, Space Stop, `y` "the belt stands still". Early speeds wait for "running", speeds that do not take are tried 3 times, pause is gone, and the Mac stays awake. This was a follow-up review of that finished change; it led to small corrections only.

**Files changed in this pass:**
- `src/treadmill/run.py` — warns when the treadmill is still "stopping" from an earlier run, because Stop could then start the belt; clearer text for a second start.
- `src/treadmill/terminal.py` — `Space STOP` comes first in the status line, so a narrow window does not cut it off.
- `src/treadmill/cli.py` — the text before a real run no longer promises that nothing moves.
- `README.md` — exit code 120, the closed terminal, Stop on a treadmill still "stopping", exit codes with an unclear unit.
- `tests/` — six new test cases (the warning, and a belt test without a working keyboard) and stronger assertions in five existing tests.

The first pass's files are in commit 3fe9dca: `session.py`, `run.py` and `terminal.py` (new), `control.py`, `belt_test.py`, `cli.py`, `simulator.py`, `recording.py`, `fitshow.py`, `ftms.py`, documentation and tests.

**Review:** 56 findings from four reviewers. Patched entries by verdict: 0 high, 5 medium, 9 low. Newly deferred: none; 2 findings repeat the item already deferred. Rejected: 40 findings (14 low, 26 false), each with its reason in the triage log.

**Follow-up review:** not recommended; nothing high was patched.

**Verification** (after the patches):
- `tests/test_control.py` 200 passed, `tests/test_belt_test.py` 183 passed, the rest 368 passed.
- `ctrl_c_while_connecting`: 20 of 20.
- Pseudo-terminal of 80 columns, simulated, default times: start, two speeds in the countdown, Stop, exit 0. The app's own `caffeinate` ran during the run and was gone afterwards. The `stays-stopping` case with `y` was checked by the automated terminal tests only.

**Residual risks:**
- For the owner to decide: after `y` ended a run, a new run may find the treadmill still "stopping". Space and Ctrl-C then send Stop, as criterion 5 demands, and that could start the belt. The app only warns. Whether the real treadmill does this is not known.
- Nothing here has moved the real belt. The ticket asks the owner for one real run beside the belt before anyone walks on it, with 10 tape passes at 3.2 km/h (28 to 30 s) and Stop during the countdown, which has never been tried.
- The filter for held keys (0.15 s) was tested with times only, not on a real keyboard.
- Closing the lid still puts a MacBook to sleep.
