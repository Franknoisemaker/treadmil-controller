---
title: 'The owner rehearses speed changes, pause and resume'
type: feature
ticket: '5'
created: '2026-12-28'
status: done
baseline_revision: 'fbc70aa52c94626bc1f37f76a660d7246668ea34'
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
      Stop sent while the belt already stands still, in the pause or in a start or resume countdown, is confirmed by the first report of speed 0.
    evidence: |-
      That speed 0 does not show that Stop worked: if the treadmill accepts Stop but lets a countdown run on, the app says "Stopped" and exits 0 just before the belt moves.
      The code is from 2.1 (see DW-1); the longer test reaches it in more places. Settled by 2.2, step 4: does an accepted Stop cancel a countdown?
    location: >-
      src/treadmill/control.py, Controller._wait_for_standstill
    severity: high (unverified)
  - summary: >-
      A treadmill that signals our own Pause as "stopped" (2ada 02 01 or 03) would end the longer test at the pause.
    evidence: |-
      Only 2ada 02 02 is expected after Pause; the other two end the run with Stop and exit 1, so resume is not tried. It is safe, and the signal is recorded.
      Settled by 2.2, step 6: what does this treadmill send when paused? Noted on 2.2.
    location: >-
      src/treadmill/control.py, Controller.on_data
    severity: medium (unverified)
  - summary: >-
      In the short belt test, a start that is sent again can restart a belt that somebody has just paused at the treadmill.
    evidence: |-
      Reproduced on the simulator: the first start arrives but its write is never confirmed, the belt is paused by hand, and the second `07` starts it again; the test then ends as "completed", exit 0. It takes a lost write confirmation and a pause within about 3 s.
      The behaviour is from 2.1, whose test requires the short test to go on after a paused report, and this story must not change the short test. The longer test is protected.
    location: >-
      src/treadmill/control.py, Controller._send; src/treadmill/belt_test.py, run_test
    severity: medium
---

<intent-contract>

## Intent

**Problem:** The belt test sends one speed, right after start, and never pauses. It cannot tell an ignored speed from one dropped during a countdown, or show how a pause is signalled. Also, a command whose answer never came can take the answer meant for a later one, Stop included.

**Approach:** Add `treadmill belt-test --long`, a fixed longer sequence through the same controller, recorder and `--real` confirmation. Add simulated treadmills that drop or ignore speeds. Make the controller settle which command an answer belongs to by sending again when it cannot tell.

## Boundaries & Constraints

**Always:**
- `Controller._write` stays the only caller of `link.write`; the cap and Stop's priority stay enforced there.
- Every way out after start was attempted sends Stop. When in doubt, tell the owner to pull the power plug.
- An answer that may belong to an earlier command never counts as the later command's answer.
- Bytes come from ftms-bytes.md only. The controller and simulator never import bleak.

**Never:**
- Connect to, scan for, or run `--real` against actual hardware, in the build or in tests (epic C4).
- Change the output, recording or behaviour of `belt-test` without a new option (answer matching apart), the speed cap, `scan` or `listen`.
- Live control, holding a speed until the belt runs, retrying refused commands other than Stop (2.3); reconnecting (2.4).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Longer test | `belt-test --long` | writes `00`, `07`, `02 c8 00`, 15 s, `02 c8 00`, 15 s, `02 96 00`, 15 s, `08 02`, 15 s, `07`, 15 s, `08 01`; prints each step as it begins and each command with its answer | exit 0 |
| Speeds obeyed | default simulator | 2.0 reported after the first request and after the second | exit 0 |
| Speeds dropped in a countdown | `--long --simulate countdown` | first request accepted, 1.0 reported; 2.0 after the second | exit 0 |
| Speeds ignored | `--long --simulate ignores-speed` | every request accepted; 1.0 reported after both | exit 0 |
| Low cap | cap 1.5 | the write point lowers 2.0 to 1.5 and says so | — |
| Conflicting options | `--long` with `--speed` or `--hold`; `--simulate` with `--real` | explains | nothing sent, no recording, exit 1 |
| Refused or unanswered speed (either), pause or resume | fault at that step | names the command ("resume", not "start") and the reason; Stop is next; no later step begins | exit 1; plug message if Stop is unconfirmed |
| Ctrl-C at any step | also in the countdown, paused, or with a command unanswered or mid-write | Stop is the next write, within 500 ms; no later step begins | exit 0 if confirmed |
| Lost first try | a speed, start or pause write times out, its retry is accepted, the first try's answer never comes; later a command with the same code | the later command's answer is held to be doubtful, the command is sent again, and is then accepted | the test goes on |
| Late first try | same, but the first try's answer arrives after the later command was written | not taken for the later command's; the later one is judged by its own answer, a refusal included | — |
| Pause never answered, then Stop | 1 to 3 pause writes, none answered | Stop is repeated until one answer must be its own; confirmed, not "not answered" | exit 1 (pause failed), no plug message |
| Late pause answer, Stop silent | — | Stop is not confirmed | plug message, exit 1 |
| Answer between two tries | arrives during the retry delay | counts; no further write | — |
| `--real --long` | device picked | safety conditions, highest speed that will be asked (after the cap), that Stop must already have worked at 1.0 km/h; connects only on the exact text | exit 1, nothing sent |

</intent-contract>

## Code Map

- `src/treadmill/control.py` -- `_Exchange`, `_send`, `_try`, `_write`, `_on_answer`, `_stop`. `_unanswered` holds one entry per write, oldest first; a timed-out write leaves its entry behind. `_try` replaces the answer future on each try, so an answer during `retry_delay` is lost.
- `src/treadmill/ftms.py` -- `command_name` names bytes; `07` is both start and resume.
- `src/treadmill/belt_test.py` -- `run_test`, `run`, `_report`; signals, `finish` and closing are to be reused as they are.
- `src/treadmill/simulator.py` -- faults are keyed by command bytes; one tick counts as one second. Start already resumes at the kept target.
- `src/treadmill/recording.py` -- `Recorder(directory, simulated, **about)`, `write(kind, channel, data, **extra)`; `replay` skips kinds it does not know. No change expected.
- `src/treadmill/cli.py` -- `cmd_belt_test`, `_pick_real`, `_confirm_real`, `SAFETY_CONDITIONS`, `build_parser`.
- `tests/test_belt_test.py` (`rehearse`, `signal_when`, `real`, `quick_cli`), `tests/test_control.py` (`Rig`, `reach`), `tests/conftest.py` (blocks real Bluetooth) -- reuse. Existing tests must pass unchanged.

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/belt_test.py`, `src/treadmill/cli.py`, `src/treadmill/control.py` -- tracer bullet: `--long` runs the whole sequence on the default simulator, with `Controller.resume()` -- thinnest path first
- [x] `src/treadmill/control.py` -- settle answers as in Design Notes; name resume as "resume" -- criterion 3
- [x] `src/treadmill/simulator.py` -- a start countdown that accepts and drops speeds, and a treadmill that accepts and ignores speeds -- criterion 2
- [x] `src/treadmill/cli.py` -- `--simulate`, option conflicts, the longer test's safety text -- criteria 2 and 6
- [x] `tests/test_control.py`, `tests/test_belt_test.py` -- every matrix row; only add tests
- [x] `README.md` -- `--long`, `--simulate`, how to read the steps in a recording
- [x] `tests/test_control.py` (`test_late_pause_answer_never_confirms_a_silent_stop`), `tests/test_belt_test.py` (`test_late_pause_answer_with_a_silent_stop_says_pull_the_plug`) -- repair: remove the race that failed verification; see the last Implementation Note. All other work above is done and stays as it is; no change in `src/`

**Acceptance Criteria:**
- Given no treadmill, when the owner runs `belt-test --long`, then the terminal shows the eight steps in order, each command with its answer, and exit 0.
- Given recordings of the three simulated treadmills, when only the files are read, then every command's step is known and the last speed reported before the next step is 2.0/2.0, 1.0/2.0 and 1.0/1.0 after the first and second request.
- Given Ctrl-C at each of the steps in turn, while its command is unanswered and during its hold, when the recording is read, then the only later command is Stop, its first entry under 500 ms.
- Given `--real --long`, when the confirmation is anything but the exact text, then no link is made.
- Given the existing tests, when they run unchanged, then they pass.

## Implementation Notes

- Built by one implementing subagent from this plan; the same one applied the review patches.
- An entry in `_unanswered` now also stays when the link raises. bleak on macOS keeps one write future per characteristic, so the error of an earlier timed-out write can surface on a later write that did arrive. The cost: after a write that truly never arrived, the next command of the same code is sent once more.
- The recording's first line has `"test": "long"` for the longer test, and `simulate` when `--simulate` is given.
- Note left with `tickets.py note` on 2.2: what it means if the longer test ends at the pause.

- Follow-up review: a "paused" report (`2ada 02 02`) before our own Pause ends the longer test with Stop, because going on would resume a belt that somebody paused at the treadmill. Since the repair run this happens at once and in every step but 6, not only before the next step: a start or resume that is sent again within its step would restart the belt. The check is in `belt_test.py` only, so the short test still goes on after such a report, as its test from 2.1 requires.
- Note left with `tickets.py note` on 2.3: after a lost write, later commands with the same code each take 3 s longer and are sent twice.

- Repair after verification failed once with `DID NOT RAISE CommandFailed` in `test_late_pause_answer_never_confirms_a_silent_stop`: the test is at fault, not the controller. It answers Pause after 0.15 s and expects the 0.1 s timeout to win. When the event loop stalls for more than 50 ms, both are due in the same pass, the answer is there when `_try` looks, and Pause is rightly accepted. Reproduced with a 0.1 s `time.sleep` in the loop. Both tests with `delays` 0.15 on Pause must instead leave Pause unanswered (`silent`) and send its answer `80 08 01` only once Stop has been written, so that order and not time decides. Their assertions stay. Tests from before the baseline stay unchanged.

- Second follow-up review: a paused report before start no longer ends the longer test, because it may only be the treadmill's resting state; `Controller.on_data` treats "stopped" the same way. From start on, the rule above holds.

## Plan Change Log

## Review Triage Log

### 2026-12-28 — Review pass

- verdicts: 28 findings — high 0, medium 5, low 13, false 6, maybe-false 4
- findings:
  - `[maybe-false]` `[defer]` blind: speed 0 confirms Stop although the belt was already still (pause, countdown) — matters only if an accepted Stop does not cancel a countdown; 2.2 step 4 settles it. Older code, but the longer test reaches it more often. Deferred.
  - `[maybe-false]` `[defer]` blind: a treadmill that signals Pause as "stopped" ends the test at step 6 — true of the code, but whether this unit does so is unknown; 2.2 step 6 settles it. Deferred, and noted on 2.2.
  - `[low]` `[patch]` blind: the recording does not name the simulated treadmill — confirmed. `simulate` is now in the first line and in the terminal's first line.
  - `[low]` `[reject]` blind: a low cap makes the longer test show nothing, without a warning — real, but each lowering is printed, the `--real` prompt shows the highest speed, and the contract asks for exactly this; a refusal adds a rule.
  - `[low]` `[patch]` blind: titles and banner state speeds that a cap prevents — the banner now shows the lower value. The titles stay: they name the request, and the write point lowers it.
  - `[low]` `[reject]` blind: the test does not judge dropped, ignored or paused — real, but speeds are printed in km/h and recorded by step, and judging is 2.2's purpose; a verdict adds logic.
  - `[low]` `[patch]` blind: the confirmation says too little about the pause — it now says that the belt starts again by itself and to stay off it until the test is complete.
  - `[false]` `[reject]` blind: a write cancelled before it begins uses up no try — only another command's `_unwind_write` cancels a write, and commands are serialised by the lock; Stop's own write is created last. Other errors before the count leave the loop.
  - `[low]` `[reject]` blind: a doubtful command is sent again only after the full timeout — real, up to 3 s, but only after a lost write; waiting gives a late answer its chance, and Stop's first write is never delayed.
  - `[low]` `[reject]` blind: `--simulate` without `--long` is not documented — real, but it works, does no harm and is in `--help`.
  - `[low]` `[reject]` blind: the number of steps is kept by hand — real, but the tests check "Step n of 8" for every step, so a mismatch fails at once.
  - `[low]` `[patch]` blind: long lines in the docstring and README — rewrapped. The one-line `--help` summary stays; it describes the default.
  - `[maybe-false]` `[defer]` edge: Stop accepted while speed already reads 0 — same as the first row; deferred.
  - `[medium]` `[patch]` edge: Stop's acceptance goes to a lost Pause, then the repeated Stop is refused — confirmed for a treadmill that refuses a second Stop. The answer cannot be told apart, so the plug advice stays, but the message now says that an answer came which may have been Stop's.
  - `[medium]` `[patch]` edge: a repeated pause or resume is refused as already in effect — same cause and same fix, for ordinary commands.
  - `[low]` `[reject]` edge: `--long` with a cap below 2.0 — same as the blind row on a low cap.
  - `[false]` `[reject]` edge: step titles use the speeds before the cap — the title names what is asked for, which is 2.0; the command's bytes and the cap in the first line show what was sent.
  - `[low]` `[patch]` edge: the banner says 2 km/h under a lower cap — same fix as the blind row.
  - `[medium]` `[patch]` gap: the short `--real` prompt could show the longer test's safety text unnoticed — new test of the short prompt's own two sentences.
  - `[maybe-false]` `[reject]` intent: if Start is answered only after a countdown, the first speed misses it — unknown until 2.2; if true it is low: commands wait for answers by design (2.1), and such a unit cannot drop the speed.
  - `[medium]` `[patch]` intent: an accepted Stop can be reported as unanswered when repeats get no answer — same cause and fix as the edge row on Stop.
  - `[false]` `[reject]` intent: sending again also repeats a command that may have been refused — the doubtful answer is the older command's; the later command's own refusal still ends the test, as tested. The contract asks for the repeat.
  - `[low]` `[reject]` intent: the doubt is printed but not recorded — real, but failed writes, repeats and raw answers are all recorded; the story asks for the step of each command only.
  - `[medium]` `[patch]` intent: a write that raises counts as never sent — confirmed in bleak's macOS code. The entry now stays; two tests added.
  - `[low]` `[reject]` intent: a cap of 1.0 makes the three recordings alike — same as the blind row on a low cap.
  - `[false]` `[reject]` intent: Ctrl-C at step 1 has exceptions — before any command the app has moved nothing; when control hangs, Stop is still the next command written.
  - `[false]` `[reject]` intent: the short test shares the changed controller — its commands, output and recording are the same; answer matching is one shared piece of code, and criterion 3 is about it.
  - `[false]` `[reject]` intent: "Stop must already have worked" is stated, not checked — the story asks the app to say it and wait for the confirmation.

### 2026-12-28 — Review pass

- verdicts: 36 findings — high 0, medium 6, low 13, false 14, maybe-false 3
- findings:
  - `[medium]` `[patch]` blind: resume can restart a belt that somebody paused at the treadmill — reproduced the cause: after `2ada 02 02` in step 4 the app still sent the next speed; paused during step 5, it would go on to pause and resume. The longer test now ends with Stop before its next step; tested for steps 3 to 5.
  - `[false]` `[reject]` blind: the prompt calls the belt safe at a moment DW-3 doubts — "complete" is printed only after step 7 was held for 15 s and Stop was confirmed; the early endings that DW-3 is about never print it, so the text then says to stay off.
  - `[false]` `[reject]` blind: the longer safety text is weaker than 2.2's plan — criterion 6 asks for exactly "Stop must already have worked at 1.0 km/h"; the order of runs and the plug run are 2.2's own steps.
  - `[low]` `[reject]` blind: one lost answer doubles later commands for the rest of the run — true of `_on_answer`, but only after a lost write, and it costs 3 s and a harmless repeat. The Design Notes rule out expiring entries by time. Noted on 2.3, where it matters more.
  - `[low]` `[patch]` blind: a write that raised counts as possibly delivered, with no explanation in the code — deliberate (first pass); a comment at the raise in `_write` now gives the reason.
  - `[low]` `[reject]` blind: a retry in step 3 spoils its measurement unnoticed — the terminal and the recording both show the failed write and the repeat with their times; a verdict would add logic.
  - `[low]` `[reject]` blind: the test does not report its result — carried: speeds are printed in km/h and recorded by step, and judging is 2.2's purpose.
  - `[low]` `[reject]` blind: a low cap makes the test meaningless, without a warning — carried: each lowering is printed, the prompt shows the highest speed, and the contract asks for this.
  - `[false]` `[reject]` blind: step titles can be false under a cap — carried: the title names the request; the command's bytes and the cap in the first line show what was sent.
  - `[medium]` `[patch]` blind: the speed after resume is not checked — same gap as the verification-gap row; now asserted for all three simulated treadmills.
  - `[low]` `[reject]` blind: the simulator cannot rehearse the two deferred risks — true, but the story names three simulated treadmills; two more options are new features, and 2.2 settles both questions.
  - `[low]` `[reject]` blind: "without being asked: stopped" misleads after our own Pause — only if this treadmill signals a pause that way, which 2.2 step 6 settles; the note on 2.2 explains the message. A reworded case adds a branch.
  - `[false]` `[reject]` blind: the hold message is wrong in the pause — the pause is what is held and Ctrl-C does send Stop then; the prompt says that the belt starts again by itself.
  - `[low]` `[patch]` blind: a timing test may be flaky — its upper limit was 0.09 s for two steps; the hold is now 0.4 s and the limit 0.39 s.
  - `[medium]` `[patch]` edge: a pause at the treadmill, then our resume — same cause and fix as the first row.
  - `[low]` `[reject]` edge: every later command of the same kind is sent twice — same as the blind row on doubled commands.
  - `[medium]` `[patch]` edge: a repeated pause or start is refused as already in effect — carried: the message says that an answer came which may have been its own.
  - `[medium]` `[patch]` edge: Stop's acceptance is absorbed and its repeats are refused — carried: same message; the plug advice stays.
  - `[low]` `[reject]` edge: `--long` with a cap below 2.0 — carried: same as the blind row on a low cap.
  - `[false]` `[reject]` edge: step titles use the speeds before the cap — carried: same as the blind row on titles.
  - `[medium]` `[patch]` gap: no test checks that the belt stands still in the pause and runs again after resume — filed evidence trusted. Steps 5 to 7 are now asserted: 1.5/0/1.5, and 1.0/0/1.0 when speeds are ignored.
  - `[low]` `[reject]` intent: the 15 s hold is tested only as an argument — true, but `test_cli_long` checks the value, and the full-length runs under Verification hold for it.
  - `[low]` `[reject]` intent: `--long --simulate` through the command line is tested only for wiring — true, but the full-length runs cover it, and the same settings run in the three-way test.
  - `[false]` `[reject]` intent: two treadmills both report 1.0 after the first request — the story compares the reports after the first and second request; the three pairs differ.
  - `[maybe-false]` `[reject]` intent: an answer that overtakes an older one could be credited wrongly — would need a treadmill that answers commands of one code out of order; 2.2's recordings would show it. Low if true: Stop also needs a report of speed 0.
  - `[false]` `[reject]` intent: a doubtful refusal is sent again — carried: the contract asks for the repeat, and the command's own refusal still ends the test.
  - `[false]` `[reject]` intent: a step can hold the same command twice — intended, documented in the README, and both entries carry the step.
  - `[false]` `[reject]` intent: a countdown while a command waits is not tested together — the controller knows nothing of countdowns, so Stop takes the path that both existing tests cover.
  - `[false]` `[reject]` intent: Ctrl-C while the first command hangs ends with exit 1 — carried: nothing has moved, and Stop is still the next command.
  - `[false]` `[reject]` intent: the plug message is tested only at the pause step — `_report` prints it from Stop's result alone, whatever step failed.
  - `[maybe-false]` `[defer]` intent: speed 0 confirms Stop although the belt already stood still — carried: deferred in the first pass; not deferred again.
  - `[false]` `[reject]` intent: criterion 6 is tested on stand-ins — required: no build or test may connect to the real treadmill.
  - `[maybe-false]` `[defer]` intent: a treadmill that signals Pause as "stopped" ends the test at step 6 — carried: deferred in the first pass; not deferred again.
  - `[false]` `[reject]` intent: the short test shares the changed controller — carried: its commands, output and recording are the same.
  - `[low]` `[reject]` intent: `--simulate` works without `--long` — carried: harmless and in `--help`.
  - `[false]` `[reject]` intent: nothing shows that the owner has read a rehearsal — a step for the owner before 2.2, not part of the build.

### 2026-12-28 — Review pass

- verdicts: 1 findings — high 0, medium 1, low 0, false 0, maybe-false 0
- findings:
  - `[medium]` `[patch]` quick: a repeated `07` can restart a belt that somebody has just paused at the treadmill — reproduced on the simulator for step 2 (first write never confirmed) and step 7 (answer credited to an older lost start); the second even ended as "complete", exit 0. It takes a lost write and a pause within about 3 s. A pause reported in any step but 6 now ends the longer test with Stop at once, which replaces the check between steps; two tests added, README corrected.

### 2026-12-28 — Review pass

- verdicts: 38 findings — high 0, medium 9, low 16, false 10, maybe-false 3
- findings:
  - `[medium]` `[patch]` blind: a paused report before start sends Stop, even before control is taken — reproduced on the simulator, on subscribing and in step 1. The check now applies only once start was attempted; two tests added.
  - `[low]` `[patch]` blind: without `2ada` a pause at the treadmill goes unnoticed and step 7 still resumes — true, but this unit has the channel, the app says when it is missing, and the prompt says to stay off until the test is complete. Requiring it would add a rule; the README now states the limit.
  - `[low]` `[patch]` blind: a pause by hand in step 6 is taken for the app's own and step 7 starts the belt — true, and the two reports are the same bytes. The README now states the consequence.
  - `[medium]` `[defer]` blind: the short test lacks this protection — reproduced: a start sent again restarts a belt paused by hand. From 2.1, and the story forbids changing the short test. Deferred.
  - `[low]` `[reject]` blind: the pause check sits in a recording callback that swallows exceptions — true, but `request_stop` only sets flags, cancels tasks and creates one, and nothing in it was found to raise. Moving it into the controller would change the short test or add a mode.
  - `[medium]` `[patch]` blind: a repeated pause, resume or speed may be refused as already in effect — carried: the message says that an answer came which may have been its own.
  - `[medium]` `[patch]` blind: a repeated Stop may be refused and give a false plug warning — carried: same message; the plug advice stays.
  - `[low]` `[reject]` blind: extra Stop tries delay the plug warning — true, about 2 s for each absorbed answer, but only after lost writes, each try is printed, and the extra tries are what settles the doubt. A limit adds logic.
  - `[maybe-false]` `[defer]` blind: a false "Stopped" in a pause or countdown is not mitigated — carried: deferred in the first pass; not deferred again.
  - `[low]` `[reject]` blind: a pause reported as "stopped" cannot be rehearsed — carried: a further simulated treadmill is a new feature, and 2.2 settles the question.
  - `[low]` `[reject]` blind: a low cap makes the longer test meaningless, without a warning — carried: each lowering is printed, the prompt shows the highest speed, and the contract asks for this.
  - `[low]` `[reject]` blind: the test does not say what it found — carried: speeds are recorded by step, and judging is 2.2's purpose.
  - `[low]` `[reject]` blind: the number of the app's own pause step is kept by hand — true, but a wrong number makes the app's own pause end the test, so every test of the full sequence fails at once.
  - `[low]` `[patch]` blind: tests of a pause by hand leave out some moments — the hold of step 7 and the time before start are now tested. Step 6 and a missing `2ada` are the stated limits above.
  - `[medium]` `[patch]` edge: a paused report before start sends Stop — same cause and fix as the first row.
  - `[low]` `[patch]` edge: a pause by hand late in step 5 is reported in step 6 — same as the blind row on step 6; same README sentence.
  - `[low]` `[patch]` edge: `--long` without `2ada` — same as the blind row on `2ada`; same README sentence.
  - `[low]` `[reject]` edge: `--long` with a cap of 1.0 — carried: same as the blind row on a low cap.
  - `[medium]` `[patch]` gap: no test covers a paused report before the first step — filed evidence trusted; same fix and tests as the first row.
  - `[medium]` `[patch]` gap: the "may have been its own" note is not tested after a refusal — filed evidence trusted. The refused speed now asserts it, and a new test covers a Stop whose repeats are refused.
  - `[medium]` `[patch]` gap (other finding): the missing check behind the first gap — same cause and fix as the first row.
  - `[medium]` `[patch]` intent: an accepted Stop can be reported as unanswered when its repeats get no answer — carried: the message says so; the two cases look the same to the app.
  - `[low]` `[reject]` intent: the doubt is printed but not recorded — carried: failed writes, repeats and raw answers are all recorded.
  - `[false]` `[reject]` intent: a command that may have been refused is sent again — carried: the contract asks for the repeat, and the command's own refusal still ends the test.
  - `[false]` `[reject]` intent: the short test shares the changed controller, and `--simulate` works without `--long` — carried: its commands, output and recording are the same.
  - `[maybe-false]` `[reject]` intent: a treadmill that answers Start only after its countdown is not simulated — carried: unknown until 2.2; low if true.
  - `[maybe-false]` `[defer]` intent: speed 0 confirms Stop although the belt already stood still — carried: deferred in the first pass; not deferred again.
  - `[false]` `[reject]` intent: Ctrl-C while the first command hangs ends with exit 1 — carried: nothing has moved, and Stop is still the next command.
  - `[false]` `[reject]` intent: ending on a pause at the treadmill is not in the story — it only ends the test earlier, with Stop; without it the app would restart a belt that somebody paused.
  - `[false]` `[reject]` intent: the longer safety text leaves out that the plug is untried — carried: criterion 6 sets this text.
  - `[false]` `[reject]` intent: notes on 2.2 and 2.3 and two ledger entries were added — records of this build, no change in behaviour.
  - `[low]` `[reject]` intent: the 15 s hold is tested only as an argument — carried: the full-length runs under Verification hold for it.
  - `[low]` `[reject]` intent: `--long --simulate` through the command line is tested only for wiring — carried: the full-length runs cover it.
  - `[low]` `[reject]` intent: only a test helper decodes the speeds — carried: judging is 2.2's purpose, and the README explains the bytes.
  - `[false]` `[reject]` intent: bleak's own behaviour is not exercised — required: no build or test may connect to the real treadmill.
  - `[false]` `[reject]` intent: Stop's 500 ms is tested with a shorter unwind time — the default is 0.2 s, and nothing else delays Stop's first write.
  - `[false]` `[reject]` intent: the plug message is tested only at the pause step — carried: `_report` prints it from Stop's result alone.
  - `[false]` `[reject]` intent: criterion 6 is tested on stand-ins — carried: required, as above.

## Design Notes

**Settling answers.** Answers carry only the command code, and a write that timed out may or may not have reached the treadmill. Keep one entry per write, oldest first: the treadmill answers commands of one code in the order they were written. When an answer goes to an older exchange while a later one with the same code has been written and is waiting, add one to the later exchange's `absorbed` count and say the answer may belong to either. Then:
- `_send`: no answer in time, but `absorbed` grew during this wait → write again instead of failing. No answer at all → fail, not resent, as now.
- Both loops allow `MAX_TRIES + absorbed` tries. Each absorbed answer uses up one old entry, so this ends.
- Report the real number of tries when Stop fails.

Example, pause unanswered, then Stop: entries `[pause, stop]`. The first `80 08 01` goes to pause and Stop is written again; the second must be Stop's. Sending any of these commands twice is harmless; a false "Stop accepted" is not. Do not expire old entries by time, or infer anything from answers to other codes: both can be wrong when an answer is very late.

**Answer future.** Keep it across tries, and replace it only after a refused Stop was read. `_try` first looks whether an answer is already there.

**Steps.** `1 take control, 2 start, 3 2.0 right after start, 4 2.0 again, 5 1.5, 6 pause, 7 resume, 8 stop`; steps 3 to 7 each hold 15 s. Print `Step 3 of 8: ...` and record `{"kind": "step", "step": "..."}` as each begins; every `command` entry of the longer test also has `step`. An early Stop carries the step it interrupted. Do this by wrapping `record` in `belt_test.py`; the controller knows nothing of steps. Begin no step once the run has ended.

**Simulator.** The countdown lasts 5 ticks after a start or resume: speed 0, `2ad3 00 0e`; then the belt runs and `2ada 04`, `2ad3 00 0d` are sent. Speeds are accepted with no `2ada 05`. Stop or Pause cancels it; a repeated start does not restart it.

**CLI.** `--speed` and `--hold` need a `None` default to notice them beside `--long`; without it they stay 1.0 and 20. For the longer test, the safety text's speed line becomes the requirement that Stop has already worked at 1.0 km/h, and the claim that the plug has never been tried is left out. The short test's text stays.

## Verification

**Commands** (independent ones run at the same time; the test files split into two or three parts):
- `uv run pytest -q` -- expected: all pass, none skipped
- `uv run treadmill belt-test --long --recordings <temp>`, plain and with each `--simulate` value -- expected: exit 0 after about 75 s, speeds as in the matrix
- `uv run treadmill belt-test --long --speed 1` -- expected: explanation, exit 1, no recording
- `git diff <baseline> -- tests/` -- expected: only additions
- `grep -rnE "^\s*(import|from) bleak" src/treadmill` -- expected: only `ble.py`, `cli.py`, `devices.py`

## Auto Run Result

Status: built

**Summary:** `treadmill belt-test --long` runs the longer test: 2.0 km/h right after start and again 15 s later, 1.5, pause, resume and stop, with each step printed and recorded. `--simulate countdown` and `--simulate ignores-speed` rehearse a treadmill that drops or ignores speeds. A late answer is not taken for a later command's: when the app cannot tell, it sends the later command again.

This run was a follow-up review with all four lenses. It found one defect in the story's code: if the treadmill already reported "paused" before start, the longer test sent Stop, even before it had control, and ended. That is fixed.

**Files changed in this run:**
- `src/treadmill/belt_test.py` — a paused report ends the longer test only once start was attempted
- `tests/test_belt_test.py` — a treadmill that was already paused; a pause by hand in step 7
- `tests/test_control.py` — a refusal after a doubtful answer says that the answer may have been the command's own, for a speed and for Stop
- `README.md` — which pauses the app cannot notice or tell from its own

**Files changed earlier in this story:** also `src/treadmill/control.py` (answer matching, repeats in case of doubt, `resume`), `src/treadmill/simulator.py` (countdown, ignored speeds), `src/treadmill/cli.py` (`--long`, `--simulate`, safety text), and one note each on tickets 2.2 and 2.3.

**Review:** 38 findings from four lenses. Patched entries: 0 high, 2 medium, 2 low. One item newly deferred: in the short test, a start that is sent again can restart a belt paused by hand (from 2.1). The two items deferred earlier stand. The diff given to the lenses left out this plan, because only the edge-case lens may see it.

Rejected findings, with the reason:
- (low) blind: the pause check sits in a recording callback that swallows exceptions — true, but `request_stop` only sets flags, cancels tasks and creates one, and nothing in it was found to raise. Moving it into the controller would change the short test or add a mode.
- (low) blind: extra Stop tries delay the plug warning — true, about 2 s for each absorbed answer, but only after lost writes, each try is printed, and the extra tries are what settles the doubt. A limit adds logic.
- (low) blind: a pause reported as "stopped" cannot be rehearsed — carried: a further simulated treadmill is a new feature, and 2.2 settles the question.
- (low) blind: a low cap makes the longer test meaningless, without a warning — carried: each lowering is printed, the prompt shows the highest speed, and the contract asks for this.
- (low) blind: the test does not say what it found — carried: speeds are recorded by step, and judging is 2.2's purpose.
- (low) blind: the number of the app's own pause step is kept by hand — true, but a wrong number makes the app's own pause end the test, so every test of the full sequence fails at once.
- (low) edge: `--long` with a cap of 1.0 — carried: same as the blind row on a low cap.
- (low) intent: the doubt is printed but not recorded — carried: failed writes, repeats and raw answers are all recorded.
- (false) intent: a command that may have been refused is sent again — carried: the contract asks for the repeat, and the command's own refusal still ends the test.
- (false) intent: the short test shares the changed controller, and `--simulate` works without `--long` — carried: its commands, output and recording are the same.
- (maybe-false) intent: a treadmill that answers Start only after its countdown is not simulated — carried: unknown until 2.2; low if true.
- (false) intent: Ctrl-C while the first command hangs ends with exit 1 — carried: nothing has moved, and Stop is still the next command.
- (false) intent: ending on a pause at the treadmill is not in the story — it only ends the test earlier, with Stop; without it the app would restart a belt that somebody paused.
- (false) intent: the longer safety text leaves out that the plug is untried — carried: criterion 6 sets this text.
- (false) intent: notes on 2.2 and 2.3 and two ledger entries were added — records of this build, no change in behaviour.
- (low) intent: the 15 s hold is tested only as an argument — carried: the full-length runs under Verification hold for it.
- (low) intent: `--long --simulate` through the command line is tested only for wiring — carried: the full-length runs cover it.
- (low) intent: only a test helper decodes the speeds — carried: judging is 2.2's purpose, and the README explains the bytes.
- (false) intent: bleak's own behaviour is not exercised — required: no build or test may connect to the real treadmill.
- (false) intent: Stop's 500 ms is tested with a shorter unwind time — the default is 0.2 s, and nothing else delays Stop's first write.
- (false) intent: the plug message is tested only at the pause step — carried: `_report` prints it from Stop's result alone.
- (false) intent: criterion 6 is tested on stand-ins — carried: required, as above.

**Follow-up review recommended:** false. No high entry was patched.

**Verification:**
- `uv run pytest -q -rs`: 438 passed, none skipped
- The two tests of an already paused treadmill failed before the fix and pass with it
- `belt-test --long` at full length on each simulated treadmill: exit 0. Last speeds in steps 3 to 7, read from the recordings: 2.0/2.0/1.5/0/1.5, 1.0/2.0/1.5/0/1.5 (countdown), 1.0/1.0/1.0/0/1.0 (ignored)
- `belt-test --long --speed 1`: explained, exit 1, no recording
- No line removed from the tests since the baseline; bleak is imported only in `ble.py`, `cli.py` and `devices.py`

**Residual risks:**
- The real treadmill has not been contacted. How it signals a pause or a countdown is for 2.2 to find out. If it does not report a pause made at its own console, the longer test cannot notice one.
- A pause by hand during step 6 cannot be told from the app's own, so step 7 still resumes.
- The short test can restart a belt paused by hand if start is sent again (deferred). 2.2 runs that test on the real belt.
- A treadmill that reports the app's own pause only after step 7 has begun would end the test there with Stop and exit 1.
- If a pause write is lost and the treadmill answers only one Stop, the app cannot confirm Stop and says to pull the plug.
- Before 2.2 the owner still reads through one recorded rehearsal.
- Other tests still check timing, with wider margins, and could fail on a heavily loaded machine.
