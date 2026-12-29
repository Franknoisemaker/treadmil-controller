---
title: 'The owner rehearses the belt test with FitShow commands'
type: feature
ticket: '6'
created: '2026-12-28'
status: done
baseline_revision: '55d9e6a6e566652041fe96bd261e90eebcdf56b2'
route: full
route_source: auto
risk: high
review: thorough
review_source: pinned
lenses_ran: [blind-hunter, edge-case-hunter, verification-gap, intent-alignment]
review_loop_iteration: 0
followup_review_recommended: false
context: ['{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md', '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md']
warnings: [oversized]
deferred: []
---

<intent-contract>

## Intent

**Problem:** The treadmill refuses control over FTMS but answers on its FitShow channel. The belt tests still send FTMS commands, so they cannot move the belt. FitShow's speed unit, its answers to commands and how it confirms a Stop are not known, and a wrong guess makes the belt too fast or claims a stop that did not happen.

**Approach:** Both belt tests send FitShow frames through the one write point and read speed, distance and time over FTMS. The app proves the speed unit before start, asks for the state all the time, repeats Stop until state and speed both show a standstill, watches for 10 more seconds, and stops a belt that is too fast. The status check also asks for the speed range. Everything is rehearsed on simulated treadmills.

## Boundaries & Constraints

**Always:**
- `Controller._write` is the only caller of `link.write`, for questions too. It enforces the cap on the frame's own speed byte, converted back to km/h, and lets no command but Stop through once the run has ended.
- Nothing is ever written to `2ad9`. Frames come from fitshow-bytes.md only; Pause is `53 06`.
- Every way out after start was attempted sends Stop. "Stopped" is said only when it is true; when in doubt, say to pull the power plug.
- Questions (`51`, `50 02`) are not commands: they go on after Stop, because Stop cannot be confirmed without them. A question never delays Stop.
- Protocol code, controller and simulator never import bleak.

**Never:**
- Connect to, scan for, or run `--real` against actual hardware, in the build or in tests (epic C4).
- Change what `scan` and `listen` do, the refusal of bad speeds, the typed confirmation, or exit code 0 only after a confirmed Stop.
- Give the status check a way to send any command.
- Try other command bytes, incline, FTMS control. Live control, holding a speed until the belt runs, retrying commands other than Stop (2.3); reconnecting (2.4).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Short test | `belt-test` | start, 1.0 km/h, hold 20 s, Stop; all FitShow frames on `fff2` | exit 0 |
| Longer test | `--long` | start, 2.0, 2.0, 1.5, pause, resume, Stop: 7 steps, steps 2 to 6 held 15 s as before | exit 0 |
| Range in km/h | `50 02 64 0a 00` | speeds in 0.1 km/h: 2.0 is `53 02 14 00` | — |
| Range in mph | `50 02 3e 06 01` | speeds in 0.1 mph: 2.0 km/h is `53 02 0c 00`; reported speed within 0.1 km/h of the request | — |
| Range fits neither, is malformed, or never comes | — | explains, shows the raw answer if any | start not sent, exit 1 |
| State before start: error, safety key, countdown, running, paused, unknown byte, none; or speed above 0 or not reported | — | says what was reported | start not sent, exit 1 |
| Speed at or above the cap | cap 2.5, mph unit, 2.5 asked | 15 is written (2.41 km/h), not 16 (2.57); says it was lowered | — |
| Raw speed frame over the cap; bad frames | any `53 02 xx 00` / incline not 0, `53 0a`, broken checksum, FTMS bytes | lowered / refused with ValueError | nothing written |
| Answers to commands | echo, odd bytes, a status frame, or none | raw bytes printed, or "no answer"; then the state is asked for and printed; the test goes on | — |
| A command's write raises or hangs | not Stop | written once only; names the command | Stop next, exit 1 |
| Ctrl-C, test end or failure after start | also in a countdown, paused, unanswered, mid-write of a command or question | Stop is the next command written, < 500 ms; only Stop follows | exit 0 if the owner stopped it and it is confirmed |
| Ctrl-C again while Stop is repeated or watched | — | Stop is written at once again, < 500 ms | — |
| Stop not confirmed after 5 s | belt runs on, countdown runs on, state or speed silent, writes fail | PULL_THE_PLUG, repeated every 5 s; Stop goes on about once a second until confirmed or the connection drops | exit 1 |
| Belt moves, or countdown/running reported, < 10 s after Stop seemed confirmed | — | Stop again at once and PULL_THE_PLUG; nothing said "stopped" | exit 1, even if confirmed later |
| Reports end during those 10 s | — | not confirmed: Stop is repeated, 5 s rule applies | exit 1 |
| Belt 60% too fast | reported > last asked + 0.3 km/h for 3 s | names both speeds, Stop | exit 1 |
| Slowing down to a lower request | also slowly, over more than 3 s | not too fast while the speed keeps falling | — |
| Treadmill ends by itself after start | error or safety key; stopped, ended or idle after it was active; paused without our Pause | names the state, Stop | exit 1 |
| Status check | `fitshow-status` | asks status, then range; prints and records the raw answers and the unit | exit 0 only if state and a clear unit came back and the belt stayed still |

</intent-contract>

## Code Map

- `src/treadmill/fitshow.py` -- `encode_frame`, `decode_frame`, `STATES`, `STATUS_QUESTION`, `read_status`, `find_channels`: reuse. No dependency on `ftms`; keep it so. Its docstring says there is deliberately no command here: no longer true, the guard is `StatusLink`.
- `src/treadmill/ftms.py` -- limits (`speed_units`, `cap_units`, `check_hold`), `read_treadmill_data`, `Monitor`: keep. Commands, answers and `2ad9`: remove once unused. `find_channels` must require only `2acd`. `Monitor` also replays old recordings (`recording.replay`), whose results must not change.
- `src/treadmill/control.py` -- keep: `_lock`/`_sends`, `_unwind_write`, `_end`, `request_stop`, `owner_stop`, `unless_ended`, `finish`, `_wait_for_stop`, exception-proof `_say`/`_record`. Drop: `_Exchange` tries, `absorbed`, `_unanswered`, `take_control`, `command_attempted` (no command precedes start now).
- `src/treadmill/belt_test.py` -- `_stop_on_signals`, `_close`, `_Steps`, `_hold`, `_report`, `run`: adapt. `_prepare` subscribes; `CannotTest` is the "nothing was sent" exit.
- `src/treadmill/ble.py` -- `BleakLink` (belt test), `BleakStatusLink` (status check; fixed questions only).
- `src/treadmill/simulator.py` -- `SimulatedTreadmill` (keep tick/latency, speed ramp, countdown, `ignores_speed`, hangs, write_errors, `drop`), `SimulatedFitShow` (status check).
- `src/treadmill/status_check.py`, `src/treadmill/cli.py` (`SAFETY_CONDITIONS`, `LONG_SAFETY_CONDITIONS`, `STATUS_CONDITIONS`, `SIMULATED`, `_confirm_real`), `README.md`.
- `tests/` -- `test_control.py` (`Rig`), `test_belt_test.py` (`rehearse`, `signal_when`, `real`, `quick_cli`), `test_ble.py` (`FakeClient`) test FTMS commands: rewrite for FitShow, keeping each safety scenario that still applies. `conftest.py`, `test_cli.py`, `test_config.py`, `test_devices.py`, `test_gatt.py` stay unchanged and pass.

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/fitshow.py`, `tests/test_fitshow.py` -- command and question frames, range and unit reading, conversion -- pure and byte-exact first
- [x] `src/treadmill/simulator.py`, `src/treadmill/control.py`, `src/treadmill/belt_test.py`, `src/treadmill/ftms.py` -- tracer bullet: the short test over FitShow on the default simulator, with polling, unit, start check, confirmed Stop and the 10 s watch
- [x] `src/treadmill/simulator.py` -- every misbehaving treadmill the matrix needs
- [x] `src/treadmill/control.py`, `src/treadmill/belt_test.py` -- the rest of the matrix, and the longer test
- [x] `src/treadmill/ble.py` -- `fff2`, by handle, `response=False`; subscribe `fff1` and the FTMS data and state channels
- [x] `src/treadmill/status_check.py`, `src/treadmill/cli.py` -- the range question; safety texts; `--simulate` choices
- [x] `tests/` -- every matrix row, on the controller or the whole test, whichever is the outer surface
- [x] `README.md` -- belt test, longer test, recording, status check, what "pull the plug" ends

**Acceptance Criteria:**
- Given any run in the test suite, when the bytes written are read, then each is an intact FitShow frame on `fff2` and none went to `2ad9`.
- Given either unit, every cap from 1.0 to 10.0 and every request from 1.0 to 12.0 in 0.1 steps, when the speed byte is converted back, then it is never above the cap, and is within 0.1 km/h of the request when that is below the cap.
- Given recordings of the treadmills that apply, drop and ignore speeds, when only the files are read, then the last speeds after the first and second request for 2.0 are 2.0/2.0, 1.0/2.0 and 1.0/1.0.
- Given Ctrl-C at each step of the longer test, while its command waits and during its hold, when the recording is read, then the only later command is Stop, with its first entry under 500 ms.
- Given a treadmill that accepts Stop but lets the countdown run on, or that ignores Stop, when the output is read, then "Stopped" is not said while it reports a countdown, a running state or a speed above 0.
- Given `--real`, short or longer, when the prompt is shown, then it says that these commands have never been tried on this treadmill and that Stop may not work, and no link exists before the exact text is typed.
- Given a finished or cut-short run, when its recording is read, then it holds with timestamps every question, command, answer, state and speed in raw bytes, the unit, and `since_stop_ms` for each Stop action.

## Implementation Notes

- Built by one implementing subagent from this plan; the same one applied the review patches.
- The too-fast timer restarts each time the belt has slowed by 0.1 km/h since its last restart, not only below the lowest report: otherwise a belt slowing in smaller steps would be stopped.
- An unasked pause now ends the short test too. Commands are never sent twice, so nothing restarts a belt that somebody paused (DW-5).
- In the recording's last line `state` stays the FTMS state, so that replay matches; the FitShow state is `fitshow_state`.
- Tests decided by time were made to depend on order: under load a stall fired a 0.1 s too-fast timer or a timed repeat of Stop. The rigs now repeat Stop after 1 s unless a test asks for less.
- `test_a_write_that_will_not_unwind_delays_stop_only_briefly` measures real time (350 ms limit). It failed once with seven test processes on four cores, and passed in every normal run.
- Notes left with `tickets.py note` on 2.2 (how our own pause may be signalled, the lost-link run) and 2.3 (no answer matching any more).
- Follow-up pass: a note left on 2.2 to update the "never been tried" texts after its first real run.
- DW-1, DW-3 and DW-5 in deferred-work.md are resolved by this change; the ledger itself was left alone.

## Plan Change Log

## Review Triage Log

### 2026-12-28 — Review pass

- verdicts: 42 findings — high 0, medium 12, low 23, false 7, maybe-false 0
- findings:
  - `[medium]` `[patch]` blind: a test in which start is ignored ends as complete, exit 0 — reproduced on a simulator that ignores start. Now says that it shows neither that start nor that Stop works, exit 1.
  - `[low]` `[reject]` blind: a speed that is never applied also exits 0 — real, but criterion 9 rehearses exactly this, speeds are printed and recorded, and judging is 2.2's purpose.
  - `[medium]` `[patch]` blind: speed reports that stop during the run go unnoticed — reproduced: the hold went on with the too-fast check blind. The run now ends with Stop after 3 s without a speed report.
  - `[low]` `[reject]` blind: unknown and study-mode states during the run are ignored — real, but they are shown on screen, raw and by code, and the speed watch goes on; ending there would hide what this treadmill sends.
  - `[low]` `[reject]` blind: our own Pause is not verified, and a differently signalled pause is blamed on somebody else — the state after Pause is printed and recorded; a pause signalled as stopped is DW-4, already open, and noted on 2.2.
  - `[medium]` `[patch]` blind: with a belt already moving the app says that no Stop was needed — reproduced. It now says that this app never started the belt and to pull the plug if it moves.
  - `[medium]` `[patch]` blind: Stop loops for ever on a dead connection that is never reported — bleak's macOS code gives no result for a write without response, so nothing else would notice. `BleakLink.write` now checks `is_connected`.
  - `[low]` `[reject]` blind: the unconfirmed Stop cannot be rehearsed from the command line — real, but it is tested, and such a rehearsal needs a simulated plug as well: a new feature.
  - `[low]` `[patch]` blind: an unreadable range frame erases a known unit — confirmed; it failed safe, with no start. A readable range now stands.
  - `[low]` `[reject]` blind: late status answers are credited to the newest question — answers carry no id. It takes an answer later than the next question, 1 s against the 0.12 s seen; the 10 s watch covers Stop.
  - `[low]` `[patch]` blind: a question can slip in while a repeated Stop is prepared — confirmed by reading; the flag is now set before unwinding, with a test.
  - `[false]` `[reject]` blind: every speed also sends incline 0 — fitshow-bytes.md prescribes it, and this treadmill has no incline (`2ad5`: 0 to 0 %).
  - `[false]` `[reject]` blind: the status check discards a good unit when the status is missing — the raw range and its unit are printed and recorded in that case too.
  - `[low]` `[patch]` blind: `assert third` checks nothing — now checks that the message came after the third Stop.
  - `[low]` `[patch]` blind: edited text not rewrapped — rewrapped.
  - `[medium]` `[patch]` edge: a lost start ends as complete — same as the first blind row.
  - `[low]` `[reject]` edge: after an ignored start, resume may start the belt — real, but starting it is what the owner confirmed, and the prompt says to stay off until the test is complete.
  - `[low]` `[reject]` edge: an ignored Pause goes on to resume — same as the blind row on Pause.
  - `[medium]` `[patch]` edge: speed reports that cease disable the too-fast check — same as the blind row on speed reports.
  - `[low]` `[reject]` edge: unknown states after start — same as the blind row on unknown states.
  - `[low]` `[reject]` edge: a safety key reported only on 2ada before start does not refuse it — needs that event in the 1 to 2 s before start while FitShow still answers idle; the FitShow state is asked for that purpose.
  - `[medium]` `[patch]` edge: a dead link without a disconnect callback — same as the blind row on the dead connection.
  - `[low]` `[patch]` edge: a malformed range erases the unit in the status check — same fix as the blind row on range frames.
  - `[medium]` `[patch]` gap: the approved times are never checked at their real values — test of the defaults added.
  - `[medium]` `[patch]` gap: no range answer is sent after start — test added.
  - `[medium]` `[patch]` gap: plug advice after Ctrl-C during the watch is not checked — test added.
  - `[medium]` `[patch]` gap: speed alone marking the belt as active is not checked — test added.
  - `[low]` `[patch]` gap: a status question that failed to send could count as asked — test added.
  - `[low]` `[patch]` gap: a late poll answer could pass for a command's answer — test added.
  - `[low]` `[patch]` gap: `assert third` checks nothing — same as the blind row.
  - `[low]` `[reject]` intent: several misbehaving treadmills exist only in tests — same as the blind row on rehearsing an unconfirmed Stop.
  - `[low]` `[reject]` intent: the status check simulates only a silent treadmill — the other range answers are tested through the whole check; more options add surface.
  - `[medium]` `[patch]` intent: the approved limits are tested only when scaled — same as the gap row on the defaults.
  - `[low]` `[patch]` intent: reaching the speed in mph is checked only at the controller — now asserted from the recordings of the short and the longer test.
  - `[low]` `[reject]` intent: odd answers and silent reports are tested only at the controller — true, but the belt test adds no code of its own there.
  - `[false]` `[reject]` intent: the screen can show the state 'stopped' before Stop is confirmed — that line quotes the treadmill's state, which criterion 4 asks for; the app's own verdict waits.
  - `[false]` `[reject]` intent: the prompt no longer asks to compare ftms-bytes.md with the specification — those bytes are no longer sent.
  - `[false]` `[reject]` intent: the status check now exits 1 without a clear unit — deliberate and in the README: 2.2 may only go on with a state and a unit.
  - `[low]` `[reject]` intent: a second Stop action before the first is written has no entry of its own — one write serves both, timed from the earlier one.
  - `[low]` `[reject]` intent: an unasked pause also ends the short test — deliberate, see Implementation Notes; it is the safe side.
  - `[false]` `[reject]` intent: nothing shows that the owner read a rehearsal — a step for the owner before 2.2, not part of the build.
  - `[false]` `[reject]` intent: DW-1 and DW-3 are still open in the ledger — no defect in the code; the ledger is kept outside this build.

### 2026-12-28 — Follow-up review pass

- verdicts: 38 findings — high 0, medium 3, low 25, false 10, maybe-false 0
- findings:
  - `[false]` `[reject]` blind: the unit is decided from two numbers, so a range of 1.0 to 10.0 mph would pass for km/h, and the unit byte is ignored — this treadmill reports 1.0 to 10.0 km/h over FTMS, so its mph range would be about 62 and 6; the byte's meaning is undocumented, and it is printed raw and recorded. The too-fast watch stands behind it.
  - `[low]` `[patch]` blind: the too-fast time begins again with each 0.1 km/h of slowing, without a total limit, and the README does not say so — the restart is what the matrix asks for (also slowly, over more than 3 s); the README now says it.
  - `[low]` `[reject]` blind: a state that is no longer reported after start does not end the run — real, but the matrix says that the test goes on without an answer or state. Speed is still watched, the safety key and a pause also come over 2ada, and a Stop without a state is never called confirmed.
  - `[low]` `[reject]` blind: a late status answer can be credited to a newer question — carried; answers carry no id. It takes an answer later than the next question, 1 s against the 0.12 s seen; the 10 s watch covers Stop.
  - `[low]` `[reject]` blind: the 5 s limit does not grow with the speed — the owner approved 5 s (criterion 6). Rehearsed at 10 km/h: confirmed in time, exit 0. A slower real belt gets the advice early, on the safe side.
  - `[low]` `[reject]` blind: commands without effect are not reported — carried; criterion 9 rehearses exactly this, speeds and states are printed and recorded, and judging is 2.2's purpose.
  - `[low]` `[reject]` blind: Ctrl-C on a treadmill that ignored start exits 0 — real, but the matrix gives exit 0 when the owner stopped it and Stop is confirmed; the test did not run to its end, and says so.
  - `[low]` `[patch]` blind: the longer prompt says that Stop worked and that the commands were never tried — criterion 11 and the plan ask for the second sentence in both prompts, and it is true until 2.2's first run. Noted on 2.2, which must update it.
  - `[low]` `[reject]` blind: the unconfirmed Stop cannot be rehearsed from the command line — carried; it is tested, and such a rehearsal needs a simulated plug as well: a new feature.
  - `[low]` `[reject]` blind: no way out while Stop is unconfirmed, also with the terminal gone — criterion 6 asks to go on while connected; the README and the advice say that pulling the plug ends the app.
  - `[low]` `[reject]` blind: the plug advice is easily lost in the output — it is in capitals and comes back every 5 s; criterion 4 asks for the lines between.
  - `[false]` `[reject]` blind: a crashed poller is not noticed — nothing in `_poll` can raise: `_ask` catches every exception, `_say` and `_record` swallow theirs, and only `finish` cancels it.
  - `[low]` `[reject]` blind: the status check records fewer details of the unit than the belt test — the raw answer, printed and recorded, holds all of them; criterion 1 asks for that and the unit.
  - `[low]` `[patch]` blind: the "never been tried" texts will be out of date — true after 2.2's first run. Same note on 2.2.
  - `[low]` `[reject]` edge: a state that is no longer answered after start does not end the run — same as the blind row.
  - `[low]` `[reject]` edge: two readable ranges that disagree before start, and the last one wins — the range is not asked again once one was read, so it takes a treadmill that contradicts itself within a second; the too-fast watch covers it.
  - `[false]` `[reject]` edge: the lowest speed is kept when the belt comes back within the limit — by design: measured from the lowest since the last request. A belt that speeds up again by itself and stays too fast for 3 s has to be stopped.
  - `[low]` `[reject]` edge: a safety key reported only on 2ada before start does not refuse it — carried; needs that event in the 1 to 2 s before start while FitShow still answers idle; the FitShow state is asked for that purpose.
  - `[low]` `[reject]` edge: in the status check, a range that first arrives in the final watch leaves an earlier "not known" entry — real, but it takes an answer over 2 s after the third question; the raw answer and the end entry are right.
  - `[medium]` `[patch]` gap: late reports around our own pause and resume are not tested — test added (pause, running, paused; resume, paused, running). It fails with either regression described.
  - `[medium]` `[patch]` gap: exit 1 after Ctrl-C with a Stop confirmed too late is not tested — test added, also for `stop_trouble` in the end entry. It fails with the regression described.
  - `[medium]` `[patch]` gap: a lower request that begins a running too-fast time again is not tested — test added. It fails with the regression described.
  - `[low]` `[reject]` intent: several misbehaving treadmills exist only in tests — carried; same as the blind row on rehearsing an unconfirmed Stop.
  - `[low]` `[reject]` intent: the status check simulates only a silent treadmill — carried; the other range answers are tested through the whole check; more options add surface.
  - `[low]` `[reject]` intent: the approved times are shown in tests only when shortened — the defaults are asserted, and the rehearsals at real timing show the 3 s and the 10 s; tests that wait them out would add minutes.
  - `[false]` `[reject]` intent: the simulated answers are a guess and the real link is only tested with a stand-in — required: no build or test may connect to the real treadmill (C4). 2.2 finds out.
  - `[false]` `[reject]` intent: status questions are written after Stop — criterion 7 cannot be met without them; "nothing but Stop" is about commands, as the plan says.
  - `[false]` `[reject]` intent: "seems to have worked" and the state 'stopped' are shown before the final verdict — carried; that line quotes the treadmill's state, which criterion 4 asks for; the app's own verdict waits.
  - `[low]` `[reject]` intent: when the first Stop write fails, the later one is only marked as a repeat — every write and failure has its own timestamp, so the time can be read from the recording.
  - `[low]` `[reject]` intent: a second Stop action before the first is written has no entry of its own — carried; one write serves both, timed from the earlier one.
  - `[low]` `[reject]` intent: the safety key on 2ada alone does not refuse a start — carried; same as the edge row.
  - `[low]` `[reject]` intent: a lost speed ends the run and a lost state does not — same as the blind row on the state.
  - `[low]` `[reject]` intent: the short test also ends when somebody pauses — carried; deliberate, see Implementation Notes; it is the safe side.
  - `[false]` `[reject]` intent: start is also refused when paused, unknown or without a speed — the matrix asks for it.
  - `[low]` `[reject]` intent: a treadmill that never became active gives exit 1, or 0 after Ctrl-C — same as the blind row on Ctrl-C.
  - `[false]` `[reject]` intent: the status check exits 0 only with a clear unit — carried; deliberate and in the README: 2.2 may only go on with a state and a unit.
  - `[false]` `[reject]` intent: notes were added to two other tickets — no defect: that is how a build tells later tickets what they must act on.
  - `[false]` `[reject]` intent: nothing shows that the owner read a rehearsal — carried; a step for the owner before 2.2, not part of the build.

## Design Notes

**Unit.** Decide from the two numbers only: highest 95 to 105 and lowest 8 to 12 is km/h; 60 to 64 and 5 to 7 is mph; the payload must be exactly 5 bytes. The meaning of the unit byte is not documented: show it raw, do not use it. 1 mile = 1.609344 km, exact `Decimal` arithmetic. A request is rounded to the nearest step; the cap is rounded down to a step. Lowest step: 10 (km/h) or 6 (mph).

**Before start.** Subscribe, then ask for the state and the range, each up to 3 times, 1 s apart, and wait up to 3 s for a speed report. Idle, ended and stopped allow a start. Paused does not: start would resume somebody's run at an unknown speed. The write point checks unit, state and speed 0 again, on reports at most 3 s old, immediately before the first start.

**Polling.** One task asks for the state once a second from subscription to the end of the run, and at once after each Stop. It never writes between a request for Stop and that Stop's write. A question's failed write is recorded and does not end the run.

**Commands.** Written once, no retries. After the write, wait up to 0.5 s for any frame on `fff1`; then ask for the state, wait up to 1 s, and print e.g. `State after 'start': start countdown, 3 s left`. No answer or no state is said, not a failure: what this treadmill answers is what 2.2 finds out. Every `fff1` frame is printed raw. FitShow states win over `2ad3`/`2ada` in the named state once one was seen.

**Stop.** Loop: write Stop, have the state asked, wait up to 1 s for confirmation (0.1 s after a failed write). Confirmed: since that Stop action, a state answer that came after a question asked since then, and a speed report, both at most 3 s old, with speed 0 and state idle, ended, stopped, error or safety key. Paused or unknown does not confirm. A timer, independent of the loop, gives the plug advice 5 s after the action and every 5 s after that. Once confirmed, say that Stop *seems* to have worked and that the app watches for 10 s; only after a quiet watch with fresh reports say "Stopped". A new Stop action (Ctrl-C again, movement) writes at once, takes its own `since_stop_ms`, and needs a new confirmation. Timed repeats carry `"repeat": true` instead. There is no other way out while connected: say that pulling the plug ends the app too.

**Too fast.** Compare in 0.01 km/h units, to avoid 1.3 - 1.0 > 0.3. Reference: the last speed asked for in km/h, after the cap; 1.0 until one is written. The 3 s timer starts at the first report over the limit and is cleared by one within it, by a lower request, and by each report at least 0.1 km/h below the lowest since the last request.

**Longer test and pause.** Paused is expected from our Pause until the treadmill is active again after our resume; any other paused report ends either test at once, so nothing restarts a belt somebody paused. `2ada` `03`, `02 01` and unexpected `02 02` count like the FitShow states; `ff` is ignored, since the app holds no FTMS control.

**Simulator choices.** `--simulate`: `countdown`, `ignores-speed`, `mph`, `unclear-unit`, `no-unit`, `too-fast`. None that ignores Stop: such a rehearsal could not be ended.

**Timing in tests.** Every wait above is a keyword argument, as today, so tests stay quick. Order, not time, must decide a test's result.

## Verification

**Commands** (the parts are independent; run them at the same time):
- `uv run pytest -q -p no:cacheprovider tests/test_control.py` -- expected: all pass
- `uv run pytest -q -p no:cacheprovider tests/test_belt_test.py` -- expected: all pass
- `uv run pytest -q -p no:cacheprovider --ignore=tests/test_control.py --ignore=tests/test_belt_test.py` -- expected: all pass
- `uv run treadmill belt-test --hold 5 --recordings <scratch>` , the same with `--simulate mph`, and `--long` with none, `countdown` and `ignores-speed`, each into its own folder -- expected: exit 0, FitShow frames only
- `uv run treadmill belt-test --simulate unclear-unit`, `no-unit`, `too-fast` -- expected: exit 1; no start in the first two
- `uv run treadmill fitshow-status --recordings <scratch>` -- expected: exit 0, unit shown
- `git diff --stat 55d9e6a -- tests/conftest.py tests/test_cli.py tests/test_config.py tests/test_devices.py tests/test_gatt.py` -- expected: empty

## Auto Run Result

Status: built

**Summary:** Both belt tests send FitShow commands and read speed, distance and time over FTMS. The speed unit and a resting state are proven before start. Stop is repeated until state and speed show a standstill, then watched for 10 s. A belt that is too fast, or whose speed is no longer reported, is stopped. The status check also asks for the speed range. Nothing connected to the real treadmill. This follow-up pass changed no app code: it added three tests, one README line and a note on 2.2.

**Files changed:**
- `src/treadmill/fitshow.py` -- command and question frames, states, range and speed unit
- `src/treadmill/control.py` -- write point, start check, polling, too-fast watch, repeated and watched Stop
- `src/treadmill/belt_test.py` -- both tests without the control step, new verdicts
- `src/treadmill/ble.py` -- writes to `fff2` only, notices a dead link
- `src/treadmill/simulator.py` -- a FitShow treadmill and its misbehaviours
- `src/treadmill/status_check.py`, `src/treadmill/cli.py` -- the range question, safety texts, `--simulate` choices
- `src/treadmill/ftms.py` -- reading only; commands removed
- `README.md`, `tests/` -- to match; this pass: when the too-fast time begins again (README), tests in `test_control.py` (2) and `test_belt_test.py` (1)
- the ticket files of 2.2 (two notes, one from this pass) and 2.3 (one note)

**Review, this pass:** 38 findings from four lenses. Patched entries: 0 high, 3 medium, 2 low. Deferred: none. The first pass is in the triage log. Rejected:
  - blind: the unit is decided from two numbers, so a range of 1.0 to 10.0 mph would pass for km/h, and the unit byte is ignored — this treadmill reports 1.0 to 10.0 km/h over FTMS, so its mph range would be about 62 and 6; the byte's meaning is undocumented, and it is printed raw and recorded. The too-fast watch stands behind it.
  - blind: a state that is no longer reported after start does not end the run — real, but the matrix says that the test goes on without an answer or state. Speed is still watched, the safety key and a pause also come over 2ada, and a Stop without a state is never called confirmed.
  - blind: a late status answer can be credited to a newer question — carried: answers carry no id. It takes an answer later than the next question, 1 s against the 0.12 s seen; the 10 s watch covers Stop.
  - blind: the 5 s limit does not grow with the speed — the owner approved 5 s (criterion 6). Rehearsed at 10 km/h: confirmed in time, exit 0. A slower real belt gets the advice early, on the safe side.
  - blind: commands without effect are not reported — carried: criterion 9 rehearses exactly this, speeds and states are printed and recorded, and judging is 2.2's purpose.
  - blind: Ctrl-C on a treadmill that ignored start exits 0 — real, but the matrix gives exit 0 when the owner stopped it and Stop is confirmed; the test did not run to its end, and says so.
  - blind: the unconfirmed Stop cannot be rehearsed from the command line — carried: it is tested, and such a rehearsal needs a simulated plug as well: a new feature.
  - blind: no way out while Stop is unconfirmed, also with the terminal gone — criterion 6 asks to go on while connected; the README and the advice say that pulling the plug ends the app.
  - blind: the plug advice is easily lost in the output — it is in capitals and comes back every 5 s; criterion 4 asks for the lines between.
  - blind: a crashed poller is not noticed — nothing in `_poll` can raise: `_ask` catches every exception, `_say` and `_record` swallow theirs, and only `finish` cancels it.
  - blind: the status check records fewer details of the unit than the belt test — the raw answer, printed and recorded, holds all of them; criterion 1 asks for that and the unit.
  - edge: a state that is no longer answered after start does not end the run — same as the blind row.
  - edge: two readable ranges that disagree before start, and the last one wins — the range is not asked again once one was read, so it takes a treadmill that contradicts itself within a second; the too-fast watch covers it.
  - edge: the lowest speed is kept when the belt comes back within the limit — by design: measured from the lowest since the last request. A belt that speeds up again by itself and stays too fast for 3 s has to be stopped.
  - edge: a safety key reported only on 2ada before start does not refuse it — carried: needs that event in the 1 to 2 s before start while FitShow still answers idle; the FitShow state is asked for that purpose.
  - edge: in the status check, a range that first arrives in the final watch leaves an earlier "not known" entry — real, but it takes an answer over 2 s after the third question; the raw answer and the end entry are right.
  - intent: several misbehaving treadmills exist only in tests — carried: same as the blind row on rehearsing an unconfirmed Stop.
  - intent: the status check simulates only a silent treadmill — carried: the other range answers are tested through the whole check; more options add surface.
  - intent: the approved times are shown in tests only when shortened — the defaults are asserted, and the rehearsals at real timing show the 3 s and the 10 s; tests that wait them out would add minutes.
  - intent: the simulated answers are a guess and the real link is only tested with a stand-in — required: no build or test may connect to the real treadmill (C4). 2.2 finds out.
  - intent: status questions are written after Stop — criterion 7 cannot be met without them; "nothing but Stop" is about commands, as the plan says.
  - intent: "seems to have worked" and the state 'stopped' are shown before the final verdict — carried: that line quotes the treadmill's state, which criterion 4 asks for; the app's own verdict waits.
  - intent: when the first Stop write fails, the later one is only marked as a repeat — every write and failure has its own timestamp, so the time can be read from the recording.
  - intent: a second Stop action before the first is written has no entry of its own — carried: one write serves both, timed from the earlier one.
  - intent: the safety key on 2ada alone does not refuse a start — carried: same as the edge row.
  - intent: a lost speed ends the run and a lost state does not — same as the blind row on the state.
  - intent: the short test also ends when somebody pauses — carried: deliberate, see Implementation Notes; it is the safe side.
  - intent: start is also refused when paused, unknown or without a speed — the matrix asks for it.
  - intent: a treadmill that never became active gives exit 1, or 0 after Ctrl-C — same as the blind row on Ctrl-C.
  - intent: the status check exits 0 only with a clear unit — carried: deliberate and in the README: 2.2 may only go on with a state and a unit.
  - intent: notes were added to two other tickets — no defect: that is how a build tells later tickets what they must act on.
  - intent: nothing shows that the owner read a rehearsal — carried: a step for the owner before 2.2, not part of the build.

**Follow-up review recommended:** false. This pass patched nothing high.

**Verification:** 616 tests passed (73 + 73 + 187 + 283, in four parallel parts). Each new test was seen to fail with the regression it is for. Rehearsals at real timing: short, mph, 10 km/h, and longer with none, countdown and ignores-speed: exit 0; unclear-unit and no-unit: exit 1, no command sent; too-fast: exit 1 after Stop; fitshow-status: exit 0. Last speeds after the two requests for 2.0: 2.0/2.0, 1.0/2.0, 1.0/1.0. Every write went to `fff2`. The five test files that had to stay unchanged are unchanged.

**Residual risks:**
- How the real treadmill answers commands, signals a pause and confirms Stop is unknown until 2.2.
- If it stops reporting its state after Stop, the app never confirms Stop and advises the plug until the connection drops, as intended.
- Whether macOS reports a lost link when Bluetooth is turned off was not tried; the lost-link run of 2.2 shows it.
- Before 2.2 the owner reads through one recorded rehearsal of each test.
