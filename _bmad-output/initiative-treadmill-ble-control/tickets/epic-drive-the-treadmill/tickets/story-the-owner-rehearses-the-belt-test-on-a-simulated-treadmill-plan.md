---
title: 'The owner rehearses the belt test on a simulated treadmill'
type: feature
ticket: '1'
created: '2026-12-27'
status: done
baseline_revision: 'fb64287f4cc04aeeabc128c748aea72db2996b50'
route: full
route_source: auto
risk: high
review: thorough
review_source: pinned
lenses_ran: [blind-hunter, edge-case-hunter, verification-gap, intent-alignment]
review_loop_iteration: 0
followup_review_recommended: false
context: ['{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md']
warnings: [oversized]
deferred:
  - summary: >-
      Stop counts as confirmed at the first report of speed 0, even if the belt had not begun to move.
    evidence: |-
      During a start countdown the speed is already 0, so the app would say "Stopped" while the belt might still start.
      Settled by the belt test (2.2): does this treadmill have a countdown, and does an accepted Stop cancel it?
    location: >-
      src/treadmill/control.py, Controller._wait_for_standstill
    severity: high (unverified)
  - summary: >-
      If the Mac goes to sleep during a long hold on the real belt, the timed Stop is not sent until it wakes.
    evidence: |-
      Nothing in the app keeps the Mac awake. The default hold is 20 s, but --hold has no upper limit, and 2.3 brings longer runs.
      Settled by: does macOS sleep when idle while a Bluetooth connection is active, on the owner's settings?
    location: >-
      src/treadmill/belt_test.py, run_test (the hold)
    severity: medium (unverified)
---

<intent-contract>

## Intent

**Problem:** The app can only listen. Before anything may move the real belt (ticket 2.2), the owner needs the whole belt test, with its speed cap, Stop and recording, proven where nothing can move.

**Approach:** Add one command, `treadmill belt-test`, that takes control, starts, sets a speed, holds it and stops. By default it runs against a simulated treadmill. `--real` runs the same code over Bluetooth after a typed confirmation. All commands pass one write point that enforces the cap and lets Stop overtake everything.

## Boundaries & Constraints

**Always:**
- Every write goes through one point, to `2ad9` of service `1826` only. The cap is enforced there, on the bytes, so a raw target command is capped too. Only the five commands in ftms-bytes.md may pass.
- The bytes and their meanings come from ftms-bytes.md only.
- Command building, frame reading, the controller, the simulator and the recording never import bleak.
- Once start has been attempted (even if its write failed), every way out sends Stop. An owner's Stop is sent at any command step, even before start.
- A failure to print or to write the recording never prevents or delays Stop.
- When in doubt whether the belt stopped, tell the owner to pull the power plug.

**Never:**
- Connect to, scan for, or run `--real` against actual hardware during the build or in tests (epic C4). Tests use stand-ins only.
- Change what `scan` and `listen` do, including with a bad speed cap in the config; `listen` still sends no command.
- Whole-workout control, resume, start-speed gate (2.3); reconnecting (2.4); incline; FitShow commands; copied QDomyos-Zwift code.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Rehearsal | `belt-test`, no options | says it is simulated; writes `00`, `07`, `02 64 00`, holds 20 s, `08 01`; prints each command with its answer | exit 0 |
| Cap | asked 12, cap 10 or config cap 5 | writes the cap (`02 e8 03` / `02 f4 01`); says it was lowered | — |
| Raw over-cap target | `02 b0 04` handed to the write point | cap written, owner told | — |
| Bad cap | 10.1, 0.9, `nan`, `inf`, `"5"`, `true`, unknown key in `[speed]` | explains the problem | nothing sent, exit 1 |
| Bad request | speed 0.9, `nan`, 1.25 (not a 0.1 step); hold negative, `nan`, `inf` | explains the problem | nothing sent, exit 1 |
| Stop while unanswered or mid-write | a command in flight, others queued | `08 01` is the next write, within 500 ms; queued commands are cancelled, never written | recording has the ms from action to write |
| Ctrl-C, repeated | SIGINT (also SIGTERM, SIGHUP) once or more | one Stop sequence, never interrupted by later signals | exit 0 if confirmed |
| Refused | answer other than `01` | names the command and the reason; only Stop may follow | exit 1 |
| Unanswered | no answer in time | same; the command is not resent | exit 1 |
| Write fails | link raises or hangs | at most 3 tries, then the test ends as above | exit 1 |
| Control refused | `00` refused | nothing else is sent, as start was never sent | exit 1 |
| Stop unconfirmed | Stop fails, is refused or unanswered 3 times; or is accepted but no fresh `2acd` frame shows speed 0 in time | tells the owner to pull the power plug | exit 1 |
| Link drops or `2ada ff` mid-run | during any step or the hold | test ends at once, Stop is attempted | plug message if unconfirmed, exit 1 |
| Late pause answer | pause unanswered, then Stop | the pause's `80 08 01` does not count as Stop's answer | Stop is resent |
| Short or unknown frame | any channel | reported with raw bytes; the test goes on | — |
| Missing FTMS | no `1826`, `2ad9` (write + indicate) or `2acd` (notify) | names everything missing | nothing sent, exit 1 |
| `--real` unconfirmed | wrong text, EOF, Ctrl-C at the prompt, or no terminal | exits without connecting | exit 1 |
| Recording cannot be created | unwritable folder | explains the problem | nothing sent, exit 1 |

</intent-contract>

## Code Map

- `src/treadmill/cli.py` -- `build_parser` (`common` adds `--config`, `--timeout`), `_load`, `choose_device`, `_print_scan`, `format_frame`, `main`. Reuse these. `_listen` turns bleak services into `Service`/`Char`: move that into a small shared helper in `gatt.py` rather than repeat it. The module docstring says nothing here writes; update it.
- `src/treadmill/gatt.py` -- `Char`, `Service`, `full_uuid`, `short_uuid`. `pick_channels` picks the FitShow channel `fff2`: do **not** use it for the belt test.
- `src/treadmill/config.py` -- `load_config` must keep ignoring `[speed]`, or a bad cap would break `scan`/`listen`.
- `tests/test_cli.py` -- `FakeClient`, `_patch_scan` patterns for a stand-in Bluetooth stack.
- `docs/hardware/captures/2026-12-27-idle-listen.txt` -- idle frames; lines are `HH:MM:SS.mmm  chan  hex`. Read-only.
- bleak 3.1 on macOS keeps one write future per characteristic. If Stop's write begins before a cancelled write has unwound, the old write deletes Stop's future and Stop hangs. Cancel the in-flight write and wait (bounded) for it to unwind first.

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/ftms.py` -- command bytes, speed conversion and limit checks, answer and frame reading, a `Monitor` holding speed, distance, time and named state -- pure protocol code
- [x] `src/treadmill/recording.py` -- JSON Lines recorder, flushed per line, plus `load_recording` -- evidence that survives a crash
- [x] `src/treadmill/control.py` -- `Link` protocol and `Controller`: the write point, queue, retries, Stop -- the safety core
- [x] `src/treadmill/simulator.py` -- `SimulatedTreadmill` link with injectable refusals, silence, write errors and hangs, missing channels, link drop -- rehearsal and tests
- [x] `src/treadmill/ble.py` -- bleak link: write with response, disconnect callback; a failing disconnect does not mask the result -- the real path, tested with a fake client
- [x] `src/treadmill/belt_test.py` -- the sequence, signal handling, printing and outcome -- one flow for both links
- [x] `src/treadmill/config.py`, `src/treadmill/cli.py`, `src/treadmill/gatt.py` -- `load_speed_cap`, the `belt-test` command, the shared helper
- [x] `tests/conftest.py` -- autouse guard that makes the real `BleakClient` and `BleakScanner` raise -- enforces C4
- [x] `tests/test_ftms.py`, `tests/test_recording.py`, `tests/test_control.py`, `tests/test_belt_test.py`, `tests/test_ble.py`, `tests/test_config.py` -- cover every matrix row
- [x] `README.md`, `config.example.toml`, `.gitignore` -- document `belt-test`, `[speed] max_kmh`, ignore `/recordings/`; the README no longer claims the app never sends a command

**Acceptance Criteria:**
- Given no treadmill and no Bluetooth, when the owner runs `uv run treadmill belt-test`, then it says it is simulated, runs the full sequence with a 20 s hold, prints each command with its answer, and exits 0.
- Given a recorded run that also pauses, when its commands are compared with the literal bytes in ftms-bytes.md, then all five match, including 1.0 and 10.0 km/h, and every command's channel is `2ad9`.
- Given Stop triggered at each step in turn, when the recording is read, then no other command follows the trigger, and Stop's entry holds the time from action to write, under 500 ms.
- Given the idle capture, when its `2acd` and `2ad3` frames are read, then speed, distance and time are 0 and the state is idle; and given frames built from ftms-bytes.md, then their known speed, distance, time and state are returned.
- Given any run, finished or cut short, when it ends, then its file holds every command, answer and notification with time, channel and raw bytes, says whether it was simulated, and replays through `Monitor` to the same readings.
- Given `--real` in an interactive terminal, when the device has been picked, then the safety conditions of epic C5 show and nothing connects until the exact text is typed.
- Given `scan` and `listen`, when the existing tests run unchanged, then they pass.

## Implementation Notes

- Built by one implementing subagent from this plan. Printing and recording run on background threads, so a paused terminal or slow disk cannot delay Stop.
- The confirmation text for `--real` is `the belt may move`. A cap between 0.1 steps rounds down (5.55 becomes 5.5 km/h).
- The matrix audit found no test for losing the treadmill during the hold; `test_losing_the_treadmill_during_the_hold` was added.
- Notes left with `tickets.py note`: on 2.2 (a start countdown and Stop) and on 2.3 (stale entries in `Controller._unanswered`; the Mac going to sleep during a run).
- Follow-up review pass: the implementing subagent belonged to an earlier session, so the patches were applied in the main session.

## Plan Change Log

## Review Triage Log

### 2026-12-27 — Review pass

- verdicts: 49 findings — high 2, medium 14, low 22, false 9, maybe-false 2
- findings:
  - `[high]` `[patch]` blind: Ctrl-Z and Ctrl-\ bypass Stop — confirmed, only three signals were handled. Both now ask for Stop; tested, and Ctrl-Z also tried on the running app.
  - `[medium]` `[patch]` blind: the treadmill stopping itself does not end the test — confirmed. `2ada 03` and `02 01` after start now end the run, attempt Stop and exit 1; `02 02` is left alone because our own Pause causes it.
  - `[low]` `[reject]` blind: the test can pass without the belt moving — real, but each reading is printed and recorded in front of the owner, and judging motion is 2.2's purpose; a check would add a new rule.
  - `[maybe-false]` `[defer]` blind: one zero-speed frame confirms Stop before the belt has moved — matters only if this treadmill has a start countdown that survives an accepted Stop; 2.2 would settle it. Deferred and noted on 2.2.
  - `[low]` `[reject]` blind: the simulator has no start countdown — real, but whether the unit has one is what 2.2 finds out (OQ-2); an early speed that is refused ends the test safely with Stop.
  - `[low]` `[reject]` blind: loss of telemetry during the hold goes unnoticed — real, but the hold is short with the owner beside the belt, and Stop is still sent and then reported unconfirmed; a staleness timer adds state.
  - `[low]` `[reject]` blind: reported speed is never compared with the cap — real, but the intent caps what is written; the reading is on screen, and the byte check against the specification comes before 2.2.
  - `[medium]` `[patch]` blind: no way to ask for Stop again, and the plug advice comes late — confirmed, up to 10 s of silence. The app now gives the plug advice as soon as it starts waiting for standstill.
  - `[low]` `[reject]` blind: the simulator keeps control after `ff` — true of the simulator, but a refused Stop (3 tries, plug message) is covered by its own tests.
  - `[medium]` `[patch]` blind: the unwind wait before Stop is doubled — confirmed (0.4 s against the planned 0.2 s). The extra wait is gone; tested with the production value.
  - `[low]` `[patch]` blind: the confirmation shows the requested speed, not the one sent — confirmed. It now shows the capped speed and the cap.
  - `[false]` `[reject]` blind: the 1.0 km/h condition is text only and hold has no limit — the story asks for the conditions to be shown and confirmed, and its decision lets the owner choose speed and time.
  - `[medium]` `[patch]` blind: an incomplete recording exits 0 — confirmed, against the README. It now exits 1.
  - `[low]` `[reject]` blind: the recording lacks device and event context — real, but the owner has one treadmill, and a drop or Stop reason is in the `end` entry; more fields were not asked for.
  - `[low]` `[reject]` blind: the plug warning is not the last line — real, but at most a few short lines follow it; repeating it adds output logic.
  - `[low]` `[reject]` blind: hung Pause writes absorb Stop's answers — real, but the belt test never pauses, and it errs towards the plug message; the obvious fix would let a late Pause answer confirm Stop. Noted on 2.3.
  - `[high]` `[patch]` edge: Ctrl-Z and Ctrl-\ while the belt runs — same defect and fix as the first row.
  - `[medium]` `[patch]` edge: stopped, paused or safety key before Stop — same defect and fix as the second row.
  - `[low]` `[reject]` edge: an answer in the 0.1 s retry delay is discarded — real, but resending any of these commands is harmless and the window follows a timeout; a fix must tell refused Stops apart.
  - `[low]` `[reject]` edge: hung Pause writes take Stop's answers — same as the blind row; noted on 2.3.
  - `[maybe-false]` `[defer]` edge: Stop accepted before the belt first moves — same as the blind row; deferred.
  - `[medium]` `[patch]` edge: Ctrl-C while the recording is saved exits 0 as "Stopped." — confirmed. It is caught, the rest is printed, and the run exits 1.
  - `[low]` `[reject]` edge: a subscription that never completes hangs — real, but nothing has been sent and Ctrl-C leaves at once.
  - `[low]` `[reject]` edge: simulated time overflows after 18 h — real, but nobody rehearses for 18 hours.
  - `[medium]` `[patch]` gap: the 500 ms limit is tested only with a short unwind — fixed with the doubled wait; the test uses the production 0.2 s.
  - `[medium]` `[patch]` gap: no test that an old zero frame is ignored — tests added for a frame before Stop and one before its answer.
  - `[medium]` `[patch]` gap: failed subscriptions are untested — tests added for all four channels.
  - `[medium]` `[patch]` gap: the Stop delay is never checked against the action — tests added with an earlier action time and a blocked event loop.
  - `[low]` `[patch]` gap: Ctrl-C after a failure might turn exit 1 into 0 — test added.
  - `[medium]` `[patch]` gap: a hanging disconnect is untested — test added; it exposed late data recorded after the `end` entry, now fixed with `Controller.closed`.
  - `[low]` `[patch]` gap: control lost before the first command is untested — test added.
  - `[medium]` `[patch]` gap (other): an incomplete recording exits 0 — same as the blind row.
  - `[low]` `[reject]` gap (other): a stale set-speed entry takes the next speed's answer — real, but the belt test sets one speed; noted on 2.3.
  - `[medium]` `[patch]` gap (other): the unwind wait can happen twice — same as the blind row.
  - `[low]` `[reject]` intent: no automated end-to-end run with no options — the plan's verification runs exactly that, with the 20 s hold.
  - `[low]` `[patch]` intent: the byte comparison with Pause does not use a recording file — it now reads a real one.
  - `[false]` `[reject]` intent: queued commands exist only in controller tests — the command itself never queues, so there is no other surface.
  - `[medium]` `[patch]` intent: the 500 ms tests use short timeouts — same as the gap row.
  - `[false]` `[reject]` intent: refusals are not tested through the CLI — the CLI returns `belt_test.run`'s result directly, and that is tested.
  - `[low]` `[reject]` intent: no test joins the CLI confirmation to `BleakLink` — the one line between them passes the address; both sides are tested with stand-ins.
  - `[low]` `[patch]` intent: `BleakLink` never meets a device with a missing channel — test added.
  - `[false]` `[reject]` intent: Stop while connecting writes nothing — no command has been sent, so the app has not moved the belt; the steps of the story are its commands.
  - `[false]` `[reject]` intent: a softer plug message before start — criterion 6 covers only runs after start was sent.
  - `[low]` `[patch]` intent: the README calls every Stop time "from your action" — corrected.
  - `[low]` `[patch]` intent: the README says every run leaves a recording — corrected; refused requests leave none.
  - `[false]` `[reject]` intent: `--real --speed` accepts more than 1.0 km/h — same as the blind row.
  - `[false]` `[reject]` intent: behaviour beyond the wording (0.1 steps, unknown `[speed]` keys, more signals, link loss) — each is in the plan and leads to no bad outcome.
  - `[false]` `[reject]` intent: an unconfirmed Stop is resent — criterion 7 allows Stop after a failure, and it stays within 3 tries.
  - `[false]` `[reject]` intent: no evidence that the owner has read a rehearsal — that is the owner's step before 2.2, not part of this build.

### 2026-12-27 — Review pass (follow-up)

- verdicts: 50 findings — high 0, medium 7, low 24, false 18, maybe-false 1
- findings:
  - `[low]` `[reject]` blind: a hung Start is written up to three times (about 9 s) before Stop — real, but the intent contract asks for exactly this (a write that hangs gets at most 3 tries, then the test ends with Stop); Ctrl-C sends Stop at once meanwhile.
  - `[low]` `[reject]` blind: Stop after control is lost never takes control back, and the simulator keeps control after `ff` — carried: true of the simulator, but a refused Stop (3 tries, plug message) is covered by its own tests; the story allows no command but Stop here.
  - `[low]` `[reject]` blind: the test can pass without the belt moving — carried: each reading is printed and recorded in front of the owner, and judging motion is 2.2's purpose.
  - `[low]` `[reject]` blind: silent telemetry or a reported speed above the target goes unnoticed during the hold — carried: the hold is short with the owner beside the belt, and the intent caps what is written.
  - `[low]` `[reject]` blind: an accepted Stop is not resent when the belt keeps running — real, but the contract settles this case: no speed 0 in time means the plug message, and the plug advice is already on screen when the wait begins. Resending adds a second retry rule.
  - `[false]` `[reject]` blind: one unknown flag in a data frame makes standstill impossible to confirm — nothing shows this unit sends another flag; if it did, the raw frame is reported and recorded and the app errs towards the plug message, as the contract asks.
  - `[low]` `[patch]` blind: the recording says "completed" when Stop was not confirmed — confirmed. `outcome` now says "Stop was not confirmed"; asserted for all eight unconfirmed-Stop cases.
  - `[low]` `[reject]` blind: the recording does not identify the treadmill, the build or the capped speed — carried: the owner has one treadmill; the speed sent is in the command's own entry.
  - `[low]` `[reject]` blind: successful writes are not recorded — real, but the answer that follows shows the write arrived, failures are recorded, and the story asks for the time from the action to the write; a new entry kind was not asked for.
  - `[false]` `[reject]` blind: `--hold` has no upper limit — carried: the story lets the owner choose speed and time.
  - `[low]` `[reject]` blind: a cap under a misspelled table or at the top level is ignored — real, but the example file has `[speed]` in place, and every run and the `--real` confirmation show the cap in force; a fix means guessing at other spellings.
  - `[low]` `[reject]` blind: the simulator cannot rehearse a start countdown — carried: whether the unit has one is what 2.2 finds out; the zero-speed risk is already deferred and noted on 2.2.
  - `[low]` `[reject]` blind: stale Pause entries can swallow every Stop answer — carried: the belt test never pauses, and it errs towards the plug message; noted on 2.3.
  - `[low]` `[reject]` blind: a paused terminal hides the plug warning and holds up the exit — real, but the owner paused it, Stop has already been sent, and the text appears on resuming; a second output route adds complexity.
  - `[low]` `[reject]` edge: a misspelled speed table or top-level `max_kmh` is ignored — same as the blind row.
  - `[maybe-false]` `[defer]` edge: the Mac may go to sleep during a long hold, so the timed Stop is not sent — could not tell whether macOS sleeps while a Bluetooth connection is active. Deferred, and noted on 2.3, whose runs are longer.
  - `[low]` `[reject]` edge: data stops arriving during the hold without a disconnect — carried: Stop is still sent and then reported unconfirmed.
  - `[low]` `[reject]` edge: a safety-key report before start does not end the test — real, but the treadmill itself holds the belt while the key is out, and such a report may only be the resting state on connecting; ending the run there could make the test impossible.
  - `[low]` `[reject]` edge: a subscription that never completes hangs — carried: nothing has been sent and Ctrl-C leaves at once.
  - `[low]` `[reject]` edge: Ctrl-C while the output is blocked can lose the plug text — same as the blind row on a paused terminal.
  - `[low]` `[reject]` edge: simulated time overflows after 18 h — carried: nobody rehearses for 18 hours.
  - `[low]` `[reject]` edge: `load_recording` lets file and encoding errors through — real, but only tests call it, and there the error is loud and clear.
  - `[low]` `[reject]` edge: a damaged last line that ends in a newline is dropped silently — real, but it needs damage from outside the app, and only tests load recordings.
  - `[medium]` `[patch]` gap: the test of an answer before the write returns would miss the wait being removed — the test now checks that each write ran to completion.
  - `[medium]` `[patch]` gap: no test of a "stopped" or safety-key report before start — the harmless-report test now covers all three reports before the first command, and both before start.
  - `[medium]` `[patch]` gap: no test of a Pause answer after the Pause write was cancelled — test added.
  - `[medium]` `[patch]` gap: no test of an answer that arrives while a timed-out write is cancelled — test added: Start is written once and no failure is recorded.
  - `[medium]` `[patch]` gap: the stderr fallback for broken output is untested — test added: the plug message reaches stderr.
  - `[medium]` `[patch]` gap: `belt-test --real --index` is never exercised — test added with two stand-in devices.
  - `[low]` `[reject]` intent: no automated run of the literal default command — carried: the plan's verification runs exactly that, with the 20 s hold; run again in this pass.
  - `[false]` `[reject]` intent: the five-command byte check uses the controller, and no test reads ftms-bytes.md — the story's own sequence has no pause, so the command cannot record one; the check reads a real recording file and its literals match the reference.
  - `[false]` `[reject]` intent: queued commands exist only in controller tests — carried: the command itself never queues.
  - `[false]` `[reject]` intent: odd frames are not tested in a full belt-test run — the belt test subscribes `Controller.on_data` directly, which is what the test feeds.
  - `[medium]` `[patch]` intent: no test reaches the unexpected-error or cancelled paths of `run_test` — confirmed. Two tests added: both paths send Stop and record it.
  - `[false]` `[reject]` intent: the recorded channel is a constant label — the real destination is tested in `test_ble.py`, with a decoy `2ad9` in another service.
  - `[low]` `[reject]` intent: no test joins the CLI confirmation to `BleakLink` — carried: one line passes the address; both sides are tested.
  - `[false]` `[reject]` intent: Stop while connecting writes nothing — carried: no command has been sent.
  - `[false]` `[reject]` intent: an off-step speed above the cap, such as 12.25, is refused instead of lowered — the contract refuses off-step requests; the app explains and sends nothing, so no speed above the cap is written.
  - `[low]` `[reject]` intent: an absurd request is reported as 655.35 km/h — real, but only above 655 km/h, and the cap still holds.
  - `[low]` `[patch]` intent: a cap between steps is shown unrounded — confirmed (5.55 shown, 5.5 enforced). `load_speed_cap` now returns the enforced cap; tested.
  - `[false]` `[reject]` intent: `BleakLink.write` itself is uncapped — the design has one write point, `Controller._write`, and it is the only caller.
  - `[false]` `[reject]` intent: the recorded Stop time leaves out Bluetooth delivery — the story asks for the time from the action to the write.
  - `[false]` `[reject]` intent: the 1.0 km/h limit is shown, not enforced — carried: the story asks for the conditions to be shown and confirmed.
  - `[false]` `[reject]` intent: more signals than Ctrl-C trigger Stop — carried: in the plan, and leads to no bad outcome.
  - `[false]` `[reject]` intent: an unprompted "stopped" or safety-key report ends the run — a fix from the first review pass; it leads only to Stop.
  - `[false]` `[reject]` intent: Stop is resent when refused or unanswered — carried: criterion 7 allows Stop after a failure, within 3 tries.
  - `[false]` `[reject]` intent: an owner's confirmed Stop exits 0 — the contract asks for it.
  - `[false]` `[reject]` intent: an incomplete recording exits 1 — a fix from the first review pass, and documented in the README.
  - `[false]` `[reject]` intent: notes were added to two later tickets — the workflow provides for such notes.
  - `[false]` `[reject]` intent: no evidence that the owner has read a rehearsal — carried: that is the owner's step before 2.2.

## Design Notes

**Write point.** `Controller._write(data)` is the only caller of `link.write`. In one synchronous step before that call it checks the allow-list, lowers an over-cap target, refuses one below 1.0 km/h, checks that Stop or an abort has not intervened (unless it is writing Stop), and records the command. With no `await` between check and write, nothing slips out after Stop. `send(data)` queues on an `asyncio.Lock`; `take_control`, `start`, `pause` and `set_speed(kmh)` build on it. The constructor validates the cap itself.

**Stop.** `request_stop(asked_at)` is synchronous, safe to call repeatedly, marks the controller ended (cancelling queued and in-flight commands) and starts one Stop task. That task waits for the in-flight write to unwind (at most 0.2 s), then writes up to 3 times, about 1 s for each write and answer. After acceptance it waits up to 10 s for a fresh `2acd` frame with speed 0, if start was attempted. Before start, a refused Stop says the app never started the belt, and still says to pull the plug if it is moving.

**Signals.** `signal.signal` handlers, installed before the first command and restored after Stop finishes, note `time.monotonic()` and hand over with `call_soon_threadsafe`, so the recorded delay includes any event-loop lag. Ctrl-C before the first command sends nothing.

**Answers.** Arm the answer future before writing, since an indication can arrive before the write returns. Match on the command code. An unmatched answer is recorded and reported.

**Numbers.** Convert km/h with `Decimal(str(x))`; `2.3 * 100` as a float truncates to 229. Clamp the encoded value to 65535 so an absurd request still reaches the cap.

**Frames.** Decode `2acd` by the documented flag bits (0, 2, 7, 8, 10) and require the exact length. Any other flag bit, length, or `2ad3`/`2ada` value is unknown.

**Recording.** `recordings/belt-test-<date>-<time>-<simulated|real>.jsonl` (`--recordings DIR`), never overwriting. First line `{"kind": "run", "simulated": true, ...}`; then for example `{"kind": "command", "t": "...", "channel": "2ad9", "bytes": "08 01", "since_stop_ms": 1.2}`, kinds `answer`, `notification`, `write-failed`, and a last `end` with the outcome. `load_recording` tolerates a cut-off last line.

**CLI.** `--speed` (1.0), `--hold` (20), `--real`, `--name`/`--index` (need `--real`), `--recordings`. Limits are checked first, then the terminal, then scan, pick, confirm, connect. Timeouts are constructor arguments so tests run fast.

## Verification

**Commands:**
- `uv run pytest -q` -- expected: all pass, none skipped
- `uv run treadmill belt-test --recordings <temp dir>` -- expected: a full simulated run, exit 0, recording with the five expected writes minus pause
- `uv run treadmill belt-test --speed 0.9` -- expected: explanation, exit 1, no recording
- `grep -rnE "^\s*(import|from) bleak" src/treadmill` -- expected: only `ble.py`, `cli.py`, `devices.py`
- `git diff <baseline> -- tests/test_cli.py tests/test_devices.py tests/test_gatt.py` -- expected: empty

## Auto Run Result

Status: built

**Summary:** `treadmill belt-test` takes control, starts, sets a speed, holds it and stops. It runs on a simulated treadmill unless `--real` is given and confirmed. One write point enforces the speed cap and lets Stop overtake everything, and each run is recorded. This follow-up review pass found no fault in the Stop or signal code; it made two small corrections and added tests.

**Files changed in this pass:**
- `src/treadmill/belt_test.py` — the recording's `outcome` no longer says "completed" when Stop was not confirmed
- `src/treadmill/config.py` — a cap between 0.1 steps is returned, shown and recorded as it is enforced
- `tests/test_control.py`, `tests/test_belt_test.py`, `tests/test_config.py` — seven more tests, and stronger checks in existing ones
- `tickets.toml` of the epic — one more note for 2.3

**Files changed before this pass:**
- `src/treadmill/ftms.py` — command bytes, limits, frame reading
- `src/treadmill/control.py` — the write point, retries and Stop
- `src/treadmill/simulator.py` — the simulated treadmill and its faults
- `src/treadmill/ble.py` — the real link over bleak
- `src/treadmill/belt_test.py` — the sequence, signals, output and exit code
- `src/treadmill/recording.py` — the recording and its replay
- `src/treadmill/cli.py`, `config.py`, `gatt.py` — the command, the cap setting, a shared helper
- `tests/` — five new test files, `conftest.py` that blocks real Bluetooth, more config tests
- `README.md`, `config.example.toml`, `.gitignore`, `tickets.toml` — documentation, settings and notes

**Review:** 50 findings from four lenses. Patched entries: 0 high, 7 medium (all missing tests), 2 low. One entry deferred: the Mac going to sleep during a long hold (see `deferred`). Rejected ("carried" means already judged in the first pass, and the code is unchanged there):
  - blind: a hung Start is written up to three times (about 9 s) before Stop — real, but the intent contract asks for exactly this (a write that hangs gets at most 3 tries, then the test ends with Stop); Ctrl-C sends Stop at once meanwhile.
  - blind: Stop after control is lost never takes control back, and the simulator keeps control after `ff` — carried: true of the simulator, but a refused Stop (3 tries, plug message) is covered by its own tests; the story allows no command but Stop here.
  - blind: the test can pass without the belt moving — carried: each reading is printed and recorded in front of the owner, and judging motion is 2.2's purpose.
  - blind: silent telemetry or a reported speed above the target goes unnoticed during the hold — carried: the hold is short with the owner beside the belt, and the intent caps what is written.
  - blind: an accepted Stop is not resent when the belt keeps running — real, but the contract settles this case: no speed 0 in time means the plug message, and the plug advice is already on screen when the wait begins. Resending adds a second retry rule.
  - blind: one unknown flag in a data frame makes standstill impossible to confirm — nothing shows this unit sends another flag; if it did, the raw frame is reported and recorded and the app errs towards the plug message, as the contract asks.
  - blind: the recording does not identify the treadmill, the build or the capped speed — carried: the owner has one treadmill; the speed sent is in the command's own entry.
  - blind: successful writes are not recorded — real, but the answer that follows shows the write arrived, failures are recorded, and the story asks for the time from the action to the write; a new entry kind was not asked for.
  - blind: `--hold` has no upper limit — carried: the story lets the owner choose speed and time.
  - blind: a cap under a misspelled table or at the top level is ignored — real, but the example file has `[speed]` in place, and every run and the `--real` confirmation show the cap in force; a fix means guessing at other spellings.
  - blind: the simulator cannot rehearse a start countdown — carried: whether the unit has one is what 2.2 finds out; the zero-speed risk is already deferred and noted on 2.2.
  - blind: stale Pause entries can swallow every Stop answer — carried: the belt test never pauses, and it errs towards the plug message; noted on 2.3.
  - blind: a paused terminal hides the plug warning and holds up the exit — real, but the owner paused it, Stop has already been sent, and the text appears on resuming; a second output route adds complexity.
  - edge: a misspelled speed table or top-level `max_kmh` is ignored — same as the blind row.
  - edge: data stops arriving during the hold without a disconnect — carried: Stop is still sent and then reported unconfirmed.
  - edge: a safety-key report before start does not end the test — real, but the treadmill itself holds the belt while the key is out, and such a report may only be the resting state on connecting; ending the run there could make the test impossible.
  - edge: a subscription that never completes hangs — carried: nothing has been sent and Ctrl-C leaves at once.
  - edge: Ctrl-C while the output is blocked can lose the plug text — same as the blind row on a paused terminal.
  - edge: simulated time overflows after 18 h — carried: nobody rehearses for 18 hours.
  - edge: `load_recording` lets file and encoding errors through — real, but only tests call it, and there the error is loud and clear.
  - edge: a damaged last line that ends in a newline is dropped silently — real, but it needs damage from outside the app, and only tests load recordings.
  - intent: no automated run of the literal default command — carried: the plan's verification runs exactly that, with the 20 s hold; run again in this pass.
  - intent: the five-command byte check uses the controller, and no test reads ftms-bytes.md — the story's own sequence has no pause, so the command cannot record one; the check reads a real recording file and its literals match the reference.
  - intent: queued commands exist only in controller tests — carried: the command itself never queues.
  - intent: odd frames are not tested in a full belt-test run — the belt test subscribes `Controller.on_data` directly, which is what the test feeds.
  - intent: the recorded channel is a constant label — the real destination is tested in `test_ble.py`, with a decoy `2ad9` in another service.
  - intent: no test joins the CLI confirmation to `BleakLink` — carried: one line passes the address; both sides are tested.
  - intent: Stop while connecting writes nothing — carried: no command has been sent.
  - intent: an off-step speed above the cap, such as 12.25, is refused instead of lowered — the contract refuses off-step requests; the app explains and sends nothing, so no speed above the cap is written.
  - intent: an absurd request is reported as 655.35 km/h — real, but only above 655 km/h, and the cap still holds.
  - intent: `BleakLink.write` itself is uncapped — the design has one write point, `Controller._write`, and it is the only caller.
  - intent: the recorded Stop time leaves out Bluetooth delivery — the story asks for the time from the action to the write.
  - intent: the 1.0 km/h limit is shown, not enforced — carried: the story asks for the conditions to be shown and confirmed.
  - intent: more signals than Ctrl-C trigger Stop — carried: in the plan, and leads to no bad outcome.
  - intent: an unprompted "stopped" or safety-key report ends the run — a fix from the first review pass; it leads only to Stop.
  - intent: Stop is resent when refused or unanswered — carried: criterion 7 allows Stop after a failure, within 3 tries.
  - intent: an owner's confirmed Stop exits 0 — the contract asks for it.
  - intent: an incomplete recording exits 1 — a fix from the first review pass, and documented in the README.
  - intent: notes were added to two later tickets — the workflow provides for such notes.
  - intent: no evidence that the owner has read a rehearsal — carried: that is the owner's step before 2.2.

**Follow-up review recommended:** false. This pass patched no `high` finding.

**Verification:**
- `uv run pytest`, in two parts: 316 passed (66 and 250), none skipped
- Each new or stronger code-path test was run against a copy of the code with the matching behaviour broken, and failed there as it should (the cap rounding test was not)
- `belt-test` with only a recordings folder given: exit 0 after a 20 s hold; wrote `00`, `07`, `02 64 00`, `08 01`; Stop written 0.2 ms after it was asked for
- `belt-test --speed 0.9`: explained, exit 1, no recording
- bleak is imported only in `ble.py`, `cli.py` and `devices.py`; the existing `test_cli.py`, `test_devices.py` and `test_gatt.py` are unchanged

**Residual risks:**
- The real Bluetooth path has only met stand-ins.
- Before 2.2 the owner still compares the rows of ftms-bytes.md not marked **device** with the official specification, and reads through one recorded rehearsal.
- The 1.0 km/h limit until Stop has worked once is shown with `--real`, not enforced.
- Some tests check timing and could fail on a heavily loaded machine.
