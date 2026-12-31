---
title: 'Stop cannot start the belt again'
type: bugfix # feature | bugfix | refactor | chore
ticket: '7' # the entry id from the ticket tree, or the story file's stem when the entry has no id; empty outside it
created: '2026-12-30'
status: done
baseline_revision: 'aa9d7c805d72baf87ee83938814582dae75bf768' # the commit the work starts from, set before any code change
route: 'full' # oneshot | full — set by step-02
route_source: 'auto' # pinned | auto — set with route by step-02
risk: 'high' # low | medium | high — set by step-02; a CI process can read it to decide how much review the change gets
review: 'thorough' # none | quick | thorough — set by step-04
review_source: 'pinned' # pinned | auto — set with review by step-04
lenses_ran: [blind-hunter, edge-case-hunter, verification-gap, intent-alignment] # ids of the lenses launched, set by step-04
review_loop_iteration: 0 # incremented by step-04 before each review loopback
followup_review_recommended: false # set by step-04 at Finalize — true if the LLM decided another review pass is worthwhile
context: []
warnings: [oversized] # optional: machine-readable warnings for orchestration, e.g. oversized, multiple-goals
deferred: # append-only machine-readable deferred review findings; each item carries summary/evidence and optional location/severity
  - summary: >-
      If Stop is pressed just as the start countdown ends, a late report of the original start can look like a new start, and the app then sends a second Stop while the treadmill is stopping.
    evidence: |-
      In the capture of 17:12:22 the start notices (2ad3 00 0d, 2ada 04) came about 0.15 s after fff1 first said running, and Stop is answered in about 0.1 s, so the order is possible. Criterion 4 asks for Stop on any such report after acceptance. Settled by 2.2: press Stop as the countdown ends and read the recording. Noted on 2.2.
    location: >-
      src/treadmill/control.py, Controller.on_data and _starts_again
    severity: medium (unverified)
  - summary: >-
      The prompt of the short real belt test still says that the power plug has not been tried on a moving belt.
    evidence: |-
      docs/hardware/fs-9f1b07.md, Belt test over FitShow, records the plug run of 2026-12-30 17:08: the belt stopped after unplugging. The sentence is from before this change and errs on the careful side.
    location: >-
      src/treadmill/cli.py, SAFETY_CONDITIONS
    severity: low
  - summary: >-
      The prompt of the real status check still says that nobody has tried the speed range question on this treadmill.
    evidence: |-
      The capture fitshow-status-2026-12-30-170753-real.jsonl shows the question asked and answered (02 50 02 64 0a 00 3c 03). The sentence is from before this change and errs on the careful side. The note "From 2.6" on 2.2 already names it.
    location: >-
      src/treadmill/cli.py, STATUS_CONDITIONS
    severity: low
---

<intent-contract>

## Intent

**Problem:** The app repeats Stop every second and on every Ctrl-C, and in the real run of 2026-12-30 repeated Stops were followed by a new countdown and a new start. It also takes a reported speed of 0 as proof of a standstill, but that speed is only the one the treadmill is set to.

**Approach:** Repeat Stop only while there is no sign that it was accepted. Judge "stopped" by the FitShow state alone, treat any new start after an accepted Stop as a failure that needs Stop and the plug, and rehearse the recorded behaviour on the simulator. Name the reported speed for what it is.

## Boundaries & Constraints

**Always:**
- Stop goes ahead of everything else; the first Stop is written within 500 ms of the action.
- *Accepted* means: a FitShow state of stopping (`04`), ended (`01`) or idle (`00`) reported after the latest Stop was begun. An echo alone, or a state from before that Stop, is not acceptance.
- While accepted and still reported (younger than `fresh_for`), no Stop is written, whatever the owner presses. Silence, or any other state, means Stop is sent again.
- "Stopped" needs 10 s of ended or idle without a break. Speed is not looked at for this.
- `Controller._write` stays the only place that writes.

**Never:** connect to the real treadmill (epic C4); change the speed cap, the unit check before start, or the typed confirmation text; live control (2.3); reconnecting (2.4).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Accepted | `04` after Stop; time passes; Ctrl-C again | One Stop; owner told it was accepted, and on Ctrl-C why it is not sent again | `04` for 5 s: advice to pull the plug, every 5 s, still no Stop |
| Already ended | Ctrl-C during the 10 s of ended | No Stop; told what is reported and to pull the plug if the belt moves | — |
| Quick presses | Ctrl-C again before Stop could be answered | No second Stop if acceptance comes within 0.4 s of the first | else Stop is sent at 0.4 s |
| Not accepted | Write failed; no state; running; countdown; paused, error or another state | Stop again after at most 1 s (a hanging write first has to be given up), or on Ctrl-C | plug advice at 5 s |
| New start | After acceptance: `fff1` `02`/`03`, `2ad3` `00 0e`/`00 0d`, `2ada` `04`, or the set speed rising from 0 | Stop at once, plug advice, exit 1 even if later confirmed | each further new start again |
| Reports end | Accepted, then no state for `fresh_for` | Stop again, exit 1 | plug advice |
| Speed 0, no resting state | `2acd` 0, `fff1` `04` or silent | Never "Stopped" | plug advice at 5 s |
| Ended, speed silent or above 0 | `01` for 10 s | "Stopped", owner asked to check the belt | — |

</intent-contract>

## Code Map

- `src/treadmill/control.py` -- `Controller`: `owner_stop`, `_stop_action`, `_stop_begins`, `_stop`, `_stop_once`, `_write_stop`, `_confirmed`, `_watch`, `_moved_again`, `_advise_the_plug`, `on_data`, `_on_fitshow`, `_on_speed`, `_check_start`, `_too_fast`, `_check_speed_is_reported`; constants `KEEPS_TRYING`, `AT_REST`, `_MACHINE_STATES`. Keep `_deliver`, `_unwind`, `_give_way`, `_check_written` and the cap as they are.
- `src/treadmill/simulator.py` -- `SimulatedTreadmill`: today Stop reports `04` for ever, and speed is the belt's.
- `src/treadmill/fitshow.py` -- `STOPPED`/`STATES[04]`: this treadmill means "stopping" (fitshow-bytes.md, States).
- `src/treadmill/ftms.py` -- `Monitor.feed` words the speed; `readings()` keys go into recordings and stay.
- `src/treadmill/belt_test.py` -- `_report`, `_outcome`. `src/treadmill/cli.py` -- `_CONDITIONS`, `SAFETY_CONDITIONS`, `LONG_SAFETY_CONDITIONS`, `SIMULATED`, `--simulate` help.
- `docs/hardware/captures/belt-test-2026-12-30-171222-real.jsonl` -- read-only evidence. A repeated Stop while stopping gave `2ad3 00 0e`; `fff1` went on saying `04`; three more Stops did not prevent `00 0d` and `2ada 04` 3.3 s later; the next Stop ended it. Speed stayed 1.0 until ended.
- `tests/test_control.py` (Stop and watch sections), `tests/test_belt_test.py` -- existing tests of the old rules must be changed to the new ones, not deleted for convenience.

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/fitshow.py` -- rename `04` to `STOPPING`, "stopping" -- it is not a resting state.
- [x] `src/treadmill/simulator.py` -- after an obeyed Stop report `04`, then `01` after `stopping` ticks (default 1) with `2ad3 00 0f`, then `00 01`; add `reports_set_speed` and `restarts_on_repeat` that act as in the capture (see Code Map) -- rehearse the real thing.
- [x] `src/treadmill/control.py` -- implement the contract; new timeout `stop_grace=0.4`; `retry_delay` 0.4, so an answer can show that a failed write arrived after all -- the fix.
- [x] `src/treadmill/ftms.py`, `control.py`, `belt_test.py` -- call the speed "set to … km/h" wherever a belt test shows it; ask the owner to check the belt with "Stopped".
- [x] `src/treadmill/cli.py` -- both safety texts say that the app cannot notice a belt that runs too fast and that the belt runs on if Bluetooth drops, and name what is untried (epic C5: change of speed, pause, resume, Stop in the countdown); add `--simulate stop-restarts` (3 s countdown, set speed reported, 2 stopping ticks, restart on repeat).
- [x] `tests/` -- cover every matrix row and AC; adapt old expectations.
- [x] `README.md` -- Stop, confirmation, reported speed, the new option, the untried commands.

**Acceptance Criteria:**
- Given `belt-test --simulate stop-restarts`, when Ctrl-C (a real signal) comes four times within 3 s, then exactly one Stop is recorded, the treadmill never starts again, Stop is confirmed and the exit code is 0.
- Given the same simulated treadmill, when Stop is written to it repeatedly while it is stopping, then its frames show the restart of the capture, so the test above can fail.
- Given a replay of the real capture's reports after Stop, when `2ad3 00 0e` arrives, then Stop is sent and the plug advised, and the run exits 1.
- Given any belt test, when the reported speed is shown, then the words say it is what the treadmill is set to.
- Given either real-run prompt, when it is shown, then it holds both new conditions and the typed confirmation is unchanged.

## Implementation Notes

- A state question still open when Stop is written makes the next answer count as old; the state is then asked again. Capture 17:10:31 shows such a late answer.
- Without acceptance after 0.2 s the state is asked once more, so a state that lags is not mistaken for a missed Stop.
- Start is now refused while the treadmill reports "stopping", which is no resting state.
- A note was added to 2.2 (the real belt test): the race of Stop with the end of the countdown.
- Nothing connected to the real treadmill.
- "Stopped" also needs a resting report from after the 10 s, so the app asks for the state once more then; before, up to 3 s of silence at the end still counted as rest.

## Plan Change Log

## Review Triage Log

### 2026-12-30 — Review pass
- verdicts: 49 findings — high 0, medium 8, low 24, false 16, maybe-false 1
- findings:
  - `[low]` `[reject]` Blind: start sign between Stop's write and its acceptance is not remembered — real, but the window is about 0.1 s; the next sign is caught, and after a detected restart the plug advice already runs. Remembering it needs new state and could answer the paired signs (1 ms apart in the capture) with a harmful second Stop
  - `[low]` `[reject]` Blind: `04` counts as acceptance during a restart — real, but criterion 1 forbids Stop while stopping is reported, and three Stops in that phase changed nothing in the capture; the start itself is caught
  - `[low]` `[patch]` Blind: "goes on sending Stop" untrue after a restart — reworded so it holds in both cases
  - `[low]` `[patch]` Blind: README silent on the hazard of a repeat without visible acceptance — sentence added
  - `[maybe-false]` `[defer]` Blind: late notice of the original start triggers a second Stop — if true medium; settled by 2.2, Stop pressed as the countdown ends
  - `[low]` `[patch]` Blind: error and safety key never confirm Stop, README silent — behaviour follows criterion 5; README says so now
  - `[false]` `[reject]` Blind: a remembered Ctrl-C is dropped without a word — the message "Stop was accepted ... does not send it again" is printed when acceptance shows, after the press
  - `[low]` `[reject]` Blind: "Stopped" does not flag a set speed that stays above 0 — criterion 5 rests on the state; the speed is on the screen and in the end record, and the owner is asked to check; a flag adds a branch
  - `[medium]` `[patch]` Blind: no test of the app through a complete simulated restart — test added, exit code 1 asserted
  - `[low]` `[reject]` Blind: other simulated treadmills report the belt's speed — only the recorded behaviour was asked for; changing the default would touch most rehearsals
  - `[low]` `[patch]` Blind: `stop-restarts` not tested through the command line — added to the parametrized test
  - `[low]` `[patch]` Blind: tight wall-clock margins — press time is measured, upper bound relaxed to 2 s
  - `[low]` `[reject]` Blind: docs/prd.md calls state 4 "stopped", help says "runs too fast" — the PRD describes FitShow treadmills in general, fitshow-bytes.md is right for this one; the simulated belt does run too fast
  - `[low]` `[reject]` Edge: start sign before the state answer is dropped — same as the first row
  - `[low]` `[reject]` Edge: FTMS signs of acceptance do not hold back a repeat — needs lost FitShow answers, never seen in the captures; criterion 2 asks for a repeat when Stop is not answered
  - `[low]` `[reject]` Edge: flipping between ended and stopping restarts the 5 s timer — never seen; needs another timer rule
  - `[low]` `[reject]` Edge: more than one old answer outstanding at Stop — answers take about 0.1 s and questions come once a second
  - `[low]` `[reject]` Edge: speed 0 reported before acceptance is forgotten — window of about 0.1 s, and the start signs on both channels still count
  - `[low]` `[reject]` Edge: app blocked for over 3 s reads as silence — sends Stop again and advises the plug, the careful error
  - `[low]` `[reject]` Edge: start reported between the end of Stop and the end of the run — one turn of the event loop
  - `[medium]` `[patch]` Edge: `2ada 02 01` shown as "stopped" while stopping — now "stopping"
  - `[low]` `[patch]` Edge: `2ad3 00 0f` shown as "not understood" at every Stop — now "stopping"
  - `[low]` `[reject]` Edge: `moves_after_stop` together with `restarts_on_repeat` — nothing combines them
  - `[low]` `[patch]` Edge: repeat after a hanging write takes up to about 2 s — README corrected; the write must be given up first
  - `[false]` `[reject]` Edge: the capture reports speed 0 from 0.6 s after `00 0e` — the speed bytes stay `64 00` until ended; the elapsed time is what turns 0
  - `[low]` `[reject]` Edge: only FitShow states count as acceptance — same as the FTMS row above
  - `[medium]` `[patch]` Gap: second state question after Stop untested — test added, fails without the question
  - `[medium]` `[patch]` Gap: immediate plug advice masked by the timer — asserted with a 60 s interval, fails without it
  - `[medium]` `[patch]` Gap: plug advice after ended turns back to stopping untested — test added
  - `[medium]` `[patch]` Gap: shipped Stop times never exercised — tests now use the defaults, fail with 0.1 s
  - `[false]` `[reject]` Intent: a press within 0.4 s is not sent at once — criterion 3 needs this; an unanswered Stop cannot be judged earlier
  - `[low]` `[reject]` Intent: start sign before recognised acceptance — same as the first row
  - `[low]` `[reject]` Intent: `04` accepted again after a restart — same as the second row
  - `[false]` `[reject]` Intent: 3 s put on "goes on reporting" — a limit is needed, and this one existed
  - `[false]` `[reject]` Intent: error and safety key no longer confirm — criterion 5 names only ended and idle
  - `[false]` `[reject]` Intent: `04` no longer permits a start — stopping is not at rest; the unit check is unchanged
  - `[false]` `[reject]` Intent: a set speed rising from 0 counts as a new start — a careful addition, not a contradiction
  - `[false]` `[reject]` Intent: other states after acceptance fail the run — as before this change
  - `[false]` `[reject]` Intent: criterion 1 tested at the controller with a short interval — the 5 s default is asserted
  - `[medium]` `[patch]` Intent: 0.4 s defaults not asserted — same as the shipped-times row
  - `[false]` `[reject]` Intent: rehearsal test rests 2 s, not 10 — the command-line rehearsal ran the full 10 s
  - `[low]` `[patch]` Intent: option not run through `cli.main` — same as the command-line row
  - `[false]` `[reject]` Intent: detection tested at the controller — each sign is covered there, the way to the exit code in the new restart test
  - `[medium]` `[patch]` Intent: exit code of a new start not asserted — same as the complete-restart row
  - `[false]` `[reject]` Intent: 10 s tested as a default only — also run in full in the rehearsal
  - `[false]` `[reject]` Intent: criterion 6 tested on a stand-in link — required by epic C4
  - `[false]` `[reject]` Intent: the replay shows detection, not prevention — prevention is shown by the four-press test
  - `[false]` `[reject]` Intent: prevention rests on the assumed cause — the ticket states and accepts that assumption
  - `[false]` `[reject]` Intent: the real treadmill's behaviour is untested — the ticket gives that to 2.2

### 2026-12-30 — Review pass
- follow-up pass on the built plan; `carried` marks a claim an earlier row already settled
- verdicts: 39 findings — high 0, medium 4, low 21, false 13, maybe-false 1
- findings:
  - `[low]` `[reject]` Blind: start sign before acceptance is dropped, exit 0 possible — carried: the window is about 0.1 s, the next sign is caught, and acting on it could answer paired signs with a harmful second Stop
  - `[low]` `[reject]` Blind: FTMS "stopping" notices do not hold back a repeat — carried: needs lost FitShow answers, never seen in the captures; criterion 2 asks for a repeat when Stop is not answered
  - `[low]` `[reject]` Blind: a discarded old answer can use up the 0.4 s — the state is asked again right after Stop, so normally both answers come within one round trip; it takes a lost answer, slow answers and a second press or failed write together, and the fix needs another wait rule
  - `[medium]` `[patch]` Blind: "for 10 s" can rest on about 7 s of reports — real, against criterion 5; `_follow` now needs a resting report from after the watch and asks for it; test added, seen to fail before the fix
  - `[low]` `[reject]` Blind: the prompt does not say that repeated Stops were followed by a start — the app says so at each press and tells the owner to use the plug; no criterion asks for it in the prompt
  - `[low]` `[reject]` Blind: held-back Ctrl-C presses are not recorded — true, but the states that held them back are recorded and the screen shows the reason; it needs a new kind of recording entry
  - `[low]` `[reject]` Blind: "Stop was accepted" can follow the plug advice during a restart — the sentence is true, the advice stands just above it and is repeated every 5 s; other wording needs another state
  - `[low]` `[defer]` Blind: outdated safety texts — the plug sentence is deferred already; the status prompt's range question is from before this change and deferred now; line 117 of the hardware note belongs to the dated 2026-12-28 section
  - `[low]` `[reject]` Blind: note "From 2.6" on 2.2 not narrowed — a build must not rewrite ticket files; whoever does 2.2 finds part of it done
  - `[low]` `[reject]` Blind: `reports_set_speed` cancels `speed_factor` and `slows_by` — true, but nothing combines them
  - `[low]` `[reject]` Blind: only `stop-restarts` behaves like the real treadmill — carried: only the recorded behaviour was asked for
  - `[low]` `[patch]` Blind: the four-press test could interrupt pytest — it now returns without a signal when the belt never runs, and fails on its own
  - `[low]` `[reject]` Blind: the capture replay does not check the exit code — it asserts `stop_trouble`; the way from there to exit code 1 is tested in the whole-restart test
  - `[low]` `[reject]` Edge: new-start notice after a repeated Stop, before its acceptance — carried: same as the first row
  - `[low]` `[reject]` Edge: two old state questions unanswered — carried: answers take about 0.1 s and questions come once a second
  - `[low]` `[reject]` Edge: lost old answer, failed write that arrived, slow answers — same as the third row
  - `[low]` `[reject]` Edge: flipping between ended and stopping puts off the plug advice — carried: never seen; needs another timer rule
  - `[low]` `[reject]` Edge: the simulator announces "stopping" for a Stop while at rest, without "idle" after it — simulator only; the app decides on the FitShow state, which stays right
  - `[low]` `[reject]` Edge: acceptance reads only the FitShow state — carried: same as the second row
  - `[medium]` `[patch]` Gap: a waiting Ctrl-C when another Stop is written first — test added, fails without the reset
  - `[medium]` `[patch]` Gap: the 10 s begin again after a new start is stopped — test added, fails without the reset
  - `[medium]` `[patch]` Gap: a lagging set speed after a second Stop — test added, fails without the reset
  - `[false]` `[reject]` Intent: a failed write is repeated after 0.4 s, not 1 s — 1 s is when it must have been repeated at the latest; nothing shows that the treadmill is stopping then
  - `[low]` `[patch]` Intent: a hanging write takes about 2 s — carried: README was corrected in the first pass; nothing changed now
  - `[false]` `[reject]` Intent: a press within 0.4 s is held — carried: criterion 3 needs this
  - `[low]` `[reject]` Intent: start report before recognised acceptance — carried: same as the first row
  - `[maybe-false]` `[defer]` Intent: late report of the original start — carried: deferred in the first pass, settled by 2.2; not deferred again
  - `[false]` `[reject]` Intent: the set speed counts as a restart sign — carried: a careful addition
  - `[false]` `[reject]` Intent: losing the state after acceptance fails the run — the contract's row "Reports end" asks for it
  - `[false]` `[reject]` Intent: "stopping" no longer allows a start — carried: stopping is not at rest
  - `[false]` `[reject]` Intent: criteria 1 and 2 tested at the controller with short times — carried: the defaults are asserted
  - `[false]` `[reject]` Intent: criterion 4 tested at the controller — carried: each sign is covered there, the exit code in the whole-restart test
  - `[false]` `[reject]` Intent: criterion 5 tested with short watches — carried: the rehearsal runs the full 10 s
  - `[false]` `[reject]` Intent: criterion 6 tested through text only — carried: the texts are what it asks for, and epic C4 forbids the real treadmill
  - `[false]` `[reject]` Intent: the four presses start only after the countdown — as in the recording; Ctrl-C during a countdown is tested in `test_ctrl_c_during_a_steps_hold`
  - `[false]` `[reject]` Intent: the four-press test does not use the command line — the rehearsal under Verification does, and was run again in this pass
  - `[false]` `[reject]` Intent: the replay shows detection, not prevention — carried: the four-press test shows prevention
  - `[false]` `[reject]` Intent: the cause is assumed — carried: the ticket accepts that
  - `[low]` `[defer]` Intent: the short prompt says the plug is untried — carried: deferred in the first pass; not deferred again

## Design Notes

- **Ended state:** the ticket forbids repeats while stopping and lists when to repeat; ended is in neither. Its verification expects one Stop for four presses, so ended also gets none.
- **Echo without a state:** counts as not answered. Sending again is the safer error when nothing shows that the treadmill is stopping.
- **Grace:** the treadmill answers in about 0.1 to 0.2 s. A press inside 0.4 s is remembered, not dropped, and stays under 500 ms.
- **Speed rising from 0 after acceptance** is a sign of a new start, never of a standstill. A speed above 0 that simply stays (it lags the state by up to 1 s) is no new start.
- **Error and safety key** no longer confirm Stop: criterion 5 names only ended and idle.

## Verification

**Commands** (run the test files at the same time; most of their time is sleeping):
- `uv run pytest -q tests/test_control.py`, `uv run pytest -q tests/test_belt_test.py`, `uv run pytest -q --ignore=tests/test_control.py --ignore=tests/test_belt_test.py` -- expected: all pass
- `uv run treadmill belt-test --simulate stop-restarts --hold 3 --recordings <scratch>` with four SIGINTs in 3 s -- expected: one Stop, exit 0

## Auto Run Result

Status: built

**Summary:** The app sends Stop again only while nothing shows that it was accepted. It says "Stopped" only after 10 s of ended or idle, answers any new start after an accepted Stop with another Stop, the plug advice and exit code 1, and calls the reported speed the one the treadmill is set to. `belt-test --simulate stop-restarts` rehearses the recording of 2026-12-30. This follow-up pass fixed one defect: up to 3 s of silence at the end of the 10 s still counted as rest.

**Files changed:**
- `src/treadmill/control.py` — when Stop is repeated, accepted and confirmed; new starts; messages. This pass: a resting report from after the 10 s is needed
- `src/treadmill/simulator.py` — stopping, then ended; restart on a repeated Stop; set speed reported
- `src/treadmill/fitshow.py`, `src/treadmill/ftms.py` — "stopping" and "set to ... km/h"
- `src/treadmill/belt_test.py`, `src/treadmill/cli.py` — request to check the belt, safety texts, new option
- `README.md`, `tests/` — the new rules. This pass: four tests added, one made safer
- the 2.2 ticket (real belt test) — one note, from the first pass

**Review (follow-up pass):** 39 findings from 4 lenses. Patched entries: 4 medium, 1 low. Newly deferred: 1 low (the status prompt's outdated sentence). Every rejected finding stands with its reason in the Review Triage Log, as do those of the first pass.

**Follow-up review recommended:** false. This pass patched nothing of high severity.

**Verification:**
- Full suite in three parallel parts: 179 + 190 + 285 = 654 passed.
- `belt-test --simulate stop-restarts --hold 30` with four real SIGINTs in about 2.4 s: one Stop, no restart, confirmed after 10 s, exit 0. The hold was 30 s instead of the planned 3 s, so that it could not end before the presses.
- The silence test failed before the fix. The three gap tests each failed with the reset they guard removed.

**Residual risks:**
- That repeated Stops caused the restart is still an assumption from one run; only 2.2 can show how the real treadmill takes a single Stop. Keep the plug in hand.
- Start signs in the roughly 0.1 s before Stop is seen as accepted are not acted on, and a late sign of the original start causes a second Stop. Both were only reasoned through; 2.2 can settle the second.
- `test_a_belt_that_is_too_fast` failed twice during the first pass, cause not looked for; it passed in this one.
