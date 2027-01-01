---
title: 'The owner sees a lost connection in the window and reconnects'
type: feature
ticket: '4'
created: '2026-12-31'
status: done
baseline_revision: 'bcc3e275f35b8caf4ee106eab6135794a4f65172'
route: 'full'
route_source: 'auto'
risk: 'high'
review: thorough
review_source: pinned
lenses_ran: [blind-hunter, edge-case-hunter, verification-gap, intent-alignment]
review_loop_iteration: 0
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/tickets/story-the-owner-sees-a-lost-connection-in-the-window-and-reconnect.md'
warnings: ['oversized']
deferred: []
---

<intent-contract>

## Intent

**Problem:** A run already survives a dropped link (2.4), but the window barely shows it: Start, Faster and Slower stay enabled, reconnecting needs the letter `r`, and after a reconnect the yellow "can no longer stop the belt" stays although it is no longer true. The CSV does not say that its distance has a gap.

**Approach:** The window always shows the state of the connection, makes a loss unmistakable, marks old readings, and gets a Reconnect button that is the existing key `r`. After a reconnect it says what the belt does. The CSV says where the distance has a gap. All 7 requirements of the story (in `context:`) apply.

## Boundaries & Constraints

**Always:**
- The window only passes keys to `Panel.press`; the Reconnect button is `RECONNECT_KEY`, nothing else. One press is one attempt.
- Stop keeps its place, size and colour and stays enabled in every state; Space is Stop whenever a run exists.
- What stands on yellow is true at that moment.
- Every button keeps its place in every state; a double click does one thing and never reaches Start.
- Simulated window at most 720 px high at its smallest, the real one 800; no text is cut there.
- Tests use stand-ins only, without a screen.

**Never:**
- No real Bluetooth, in the build or a test; never run `treadmill window --real` without stand-ins.
- No change to `control.py`, `run.py`, `session.py`, `ble.py`, `terminal.py` or `simulator.py`: how a drop is noticed and what a reconnect sends is 2.4's.
- No reconnecting by itself, no remembered Stop, no change to leaving (3.1), no edit of ticket files.
- Not the real belt (3.5).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Connection shown | choosing a treadmill; run over; never connected | "NOT CONNECTED" | — |
| | first connection under way | "CONNECTING" | — |
| | connected | "CONNECTED"; silent: "CONNECTED, NO DATA" | — |
| | dropped, also while leaving or left since | "CONNECTION LOST"; during an attempt: "CONNECTION LOST, RECONNECTING" | — |
| Drop, start was sent | any moment of a run | within 1 s: connection in white on red, yellow plug advice, readings marked old, Start/Faster/Slower disabled, Stop and Reconnect enabled | — |
| Drop, never started | connected, at rest | the same without the plug advice | — |
| Stop or Space while lost | also during an attempt | says it cannot be sent; nothing written, then or after a reconnect | — |
| Silent link | no data for the time of 2.4 | its warning on yellow, readings marked old, Stop is written | data again: both gone |
| Silent, then dropped | | the silence warning ("Stop is still sent") is gone | — |
| Reconnect, belt runs | start sent earlier in this run | heading: connected again, belt moving, its set speed, live; yellow gone; Faster, Slower, Stop work | state not known yet: heading says that it is being asked |
| Reconnect, countdown | as above | "about to move" | — |
| Reconnect, at rest | | heading says at rest; Start works | — |
| Stop unconfirmed before the drop | then reconnect | that stands on yellow until the run is over or the owner starts again | — |
| Reconnect fails | unreachable, hangs, channel missing | reason on yellow, with the plug advice if start was sent; Reconnect enabled again; no further attempt | never started: reason without plug advice |
| During an attempt | | window responds, Reconnect disabled, closing ends the app | — |
| CSV: drop with belt possibly moving | reconnected, left, or dropped again | `disconnect` row and final results say the distance has a gap, how often and how long | app killed: the row still says it |
| CSV: drop at rest, or `distance = "none"` | | no word of a gap | — |

</intent-contract>

## Code Map

- `src/treadmill/panel.py` -- `WindowRun` (subclass of `Run`; override `_is_connected`, `_is_lost`, `_has_taken_over`, each calling super, and extend `view`), `RunView`/`View` (tests build them by position: new fields go last, with defaults), `_IN_A_WINDOW` (rewrites terminal wording), `_main.note` (sees every record, on the run's thread, BEFORE the messages about it), `say` (sets `_plug` from "PULL THE POWER PLUG", `_warning` from "WARNING ... pull the power plug"; only `_run_is_over` clears them, which is the bug above), `_run_is_over`.
- `src/treadmill/run.py` -- read only. `readings()` has `lost`, `reconnecting`, `silent`. `started_in_this_run` stays True over reconnects, so `RunView.started` does not show that the belt runs now: today's heading wrongly says "Run in progress" after a reconnect to a belt at rest. `_is_lost` returns early, still "connected", when the owner is leaving. Messages: `HOW_TO_GO_ON`, `STOP_UNCONFIRMED`, "Could not reconnect: ...", "The belt is moving. ...".
- `src/treadmill/control.py` -- read only. Records `disconnect`, `silent`, `heard-again`, `taken-over`; `run.py` records `reconnect`, `reconnect-result` (`connected`, `reason`).
- `src/treadmill/window.py` -- `Window.__init__` (layout; top row `notice`; grid of captions and `values`), `refresh` (shows first what matters most, in case later code raises), `heading`, `Fitted`, `Button`. `Stage` holds the run page of the real window; it has a fixed height of 408 and no room to spare (792 of 800 px in all; simulated 684 of 720).
- `src/treadmill/workout.py` -- `Workout._other` (disconnect: `_forget_connection`, `drops`), `_forget_connection`, `record` (`end`), `begin_run`, `summary`. Nothing is added to distance across a drop already. All three parts of a drop already have rows.
- `tests/test_panel.py` -- `Driven` (`drop()`, `going()`), `simulated("link-drops")`. `tests/test_window.py` -- `Shown`, `staged`, `App` (whole process), `views()`/`WARNINGS` and `test_stop_is_always_there_and_nothing_moves` (6 buttons, one set of places), `test_headings`. `tests/test_workout.py` -- `Fed`, `test_a_drop_is_in_the_csv`.

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/panel.py` -- connection state and what a reconnect found, in the view; yellow texts that end when they stop being true; window wording for reconnecting -- R4
- [x] `src/treadmill/window.py` -- connection label, old readings, disabled buttons, Reconnect, headings -- R4
- [x] `src/treadmill/workout.py` -- the gap -- R5
- [x] `tests/test_panel.py`, `tests/test_window.py`, `tests/test_workout.py` -- every matrix row and criterion, by the window's own buttons and keys where a person would use them; change an existing test only where this plan changes behaviour, and weaken none about Stop
- [x] `README.md` -- losing the connection in the window, Reconnect, when yellow ends, the gap in the CSV; correct "which has no button yet"

**Acceptance Criteria:**
- Given a run in the window on a belt that runs, when the link drops, then within 1 second of the drop a test reads from the window itself: connection lost, plug advice, old readings, the three buttons disabled, Stop enabled.
- Given a lost connection, when Reconnect is clicked once and works, then the writes of the new connection are questions only until the owner presses something, and the window shows live readings again.
- Given that belt, when Faster, Slower and Stop are then clicked, then each is written, and Stop within 500 ms.
- Given Space pressed while lost, when the owner has reconnected, then no Stop is written.
- Given the window for the real treadmill with stand-ins, when its link drops and Reconnect is clicked, then it connects to the same device with no new scan, pick or text.
- Given `treadmill window --simulate link-drops` in a process of its own, when the run drops, Reconnect is pressed (fails) and pressed again (works), then speed changes and Stop work, and its one CSV holds the drop, both attempts with their results, and the gap.
- Given any view at the smallest size, then connection label, headings, warnings and captions are not cut, and all buttons keep their places.
- Given the files named under Never, when compared with the baseline, then they are unchanged, and the terminal tests pass unchanged.

## Implementation Notes

- `panel.py`: `RunView.connection` and `RunView.found`, `View.connection`, `lost` and `old`; the yellow area has four parts, each with its own end. `window.py`: connection label, `(OLD)` captions, `OnceButton` for Reconnect. `workout.py`: `gaps` and their length, in the `disconnect` row and the results.
- A double click on Reconnect, or a held `r`, counts as one attempt.
- If a run ends unconfirmed after a reconnect, the plug advice comes back on yellow, since the reconnect had cleared it.
- Start sent but not answered before the drop counts as a gap, whatever state was reported before.
- For some milliseconds after a reconnect, until the speed unit is known, `Run` refuses Faster and Slower and says "Press again in a moment". That is 2.4's rule and stays. Two new tests pressed inside such a moment and failed now and then; they now wait, and 27 of 27 rounds under load passed.
- Noted on 3.5: what only real Bluetooth can show.

## Plan Change Log

## Review Triage Log

### 2027-01-01 — Review pass
- verdicts: 40 findings — high 0, medium 5, low 18, false 17, maybe-false 0
- findings:
  - *Blind Hunter*
  - `[low]` `[reject]` a silent link leaves a gap the CSV does not name — the story asks for the time without a connection; the README says that gaps over 3 s between readings add nothing, and `silent` has its own row. On a started belt the 3 s guard has stopped it by then
  - `[false]` `[reject]` the gap's length is too short — the text gives how long the connection was lost, and that is what it measures
  - `[low]` `[reject]` with distance `none` the running time's gap is not named — the intent contract has no word of a gap there; the `disconnect` row still shows the drop
  - `[low]` `[patch]` Stop after a failed attempt puts the plug advice on yellow twice — reproduced; the sentence now leaves the failure text, the reason stays; test added
  - `[low]` `[reject]` Stop pressed while lost leaves plug advice in a run never started — true, but the advice is correct and on the safe side, and the owner had just asked for Stop; needs more state
  - `[medium]` `[patch]` the heading does not say that the belt moves while its set speed is unknown — reproduced with a quiet speed channel; countdown and running now always say so; tests added
  - `[low]` `[reject]` "Connected again" never expires — it stays true and shows the live speed; an expiry adds state
  - `[low]` `[reject]` final readings are not marked old after a normal end — as in 3.1; the heading and the label say that the run is over
  - `[low]` `[patch]` layout tests miss a drop while closing — `views()` now has it; the other two combinations are covered by `test_headings` and `test_every_warning_fits_in_the_real_window`
  - `[low]` `[patch]` the whole-app test can click a button not enabled yet — it refreshes the window before each click now
  - `[low]` `[patch]` no test of the gap over two runs — added; every run records its `end`, which closes an open gap
  - `[low]` `[reject]` yellow goes by message text — so since 3.1; changed wording fails the tests that compare it
  - `[low]` `[patch]` README omits CONNECTION LOST, RECONNECTING — named
  - `[low]` `[patch]` README lines too long, one sentence unclear — rewrapped and reworded
  - `[false]` `[reject]` the plan file contradicts itself — about the plan file only; filled in at finalize
  - `[low]` `[patch]` readability of tests — docstring and blank lines corrected
  - *Edge Case Hunter*
  - `[low]` `[reject]` a later run whose first connection drops before any state counts as a gap — a fraction of a second, and errs on the careful side; the design says that unknown counts
  - `[medium]` `[patch]` moving belt without a set speed — same as Blind Hunter's
  - `[low]` `[patch]` plug advice twice — same as Blind Hunter's
  - `[low]` `[reject]` plug advice in a run never started — same as Blind Hunter's
  - `[medium]` `[patch]` "Stop was NOT CONFIRMED" vanishes after a second drop at rest — reproduced, against the matrix; a reconnect no longer clears it; test added
  - *Verification Gap*
  - `[medium]` `[patch]` Start, Faster and Slower unchecked during an attempt — asserted
  - `[medium]` `[patch]` "at rest" with a set speed unchecked — test added
  - `[low]` `[patch]` the refused Stop's text unchecked when an attempt begins or fails — both asserted
  - `[low]` `[patch]` heading of a drop while closing unchecked — asserted
  - *Intent Alignment* (descriptive; no requirement found without an implementation)
  - `[false]` `[reject]` the gap remark is conditional — at rest nothing is missing from the distance, and without a distance there is none
  - `[false]` `[reject]` drops before the first start are not in the CSV — a workout begins with the first start (epic)
  - `[false]` `[reject]` Faster is refused until the state is known — what a reconnect may send is 2.4's; Stop works at once
  - `[false]` `[reject]` no Reconnect while closing — 3.1's rules on leaving
  - `[false]` `[reject]` "cannot be mistaken" is shown by colour and text only — the epic wants tests without a person; 3.5 has the owner
  - `[false]` `[reject]` 1 second is timed from a simulated drop — 2.4 defines it from macOS reporting the drop
  - `[false]` `[reject]` Stop while lost — covered by button and by Space
  - `[false]` `[reject]` the letters while lost have no new test — covered in `test_run.py` and `test_terminal.py`, and `Panel.press` passes them on
  - `[false]` `[reject]` silence is tested with a shorter limit — `test_control.py` checks the default of 5 s
  - `[false]` `[reject]` reconnecting uses stand-ins — real Bluetooth is forbidden here
  - `[false]` `[reject]` the real-path test clicks only Stop — the same `Run` and window code as in the simulated test
  - `[false]` `[reject]` hanging and missing channels are tested at the panel — the window shows that text as it is
  - `[false]` `[reject]` responsiveness is sampled briefly — attempts run on the panel's thread, and closing during one is tested
  - `[false]` `[reject]` gap variants are tested on the calculator — one whole-process test reads the file
  - `[false]` `[reject]` no new test that leaving has no `disconnect` — `test_a_workout_can_be_read_from_its_csv_alone` asserts it

## Design Notes

- **Connection state:** one value in `RunView`, worked out in `WindowRun`; `View` says "not connected" when choosing or over, except after a run left while lost. A drop while leaving counts as lost at once, though `Run` still says connected.
- **Label:** in the top row beside the notice, so it costs little height: about 36 px high in the simulated window, whose notice can be long and wraps, 24 px in the real one. Plain when connected, white on red when lost. The words carry the meaning, not only the colour.
- **Old readings:** captions of state, set speed and elapsed time say OLD, and their values are greyed, when lost or silent. Workout totals are not readings. Changing captions must not move anything.
- **Reconnect** takes the place of New run while the connection is lost: New run is never possible then. So no extra height, and it is far from Start. The `y` confirmation button keeps its own place.
- **Yellow:** clear both texts when a reconnect worked (record `reconnect-result`, connected), before the messages that follow it; then `STOP_UNCONFIRMED` counts as such a text, until the run is over or a start command is recorded. Clear the silence warning at `heard-again` and at `disconnect`. "Could not reconnect" counts also without plug advice. Other plug warnings stay as 3.1 wants.
- **Headings after a reconnect:** state still unknown; taken over (moving, or about to, with the live set speed); at rest. A start of its own on this connection, Stop and silence have their usual headings.
- **Late Stop:** a real press that a frozen window delivers only after a reconnect is still sent, as everywhere: it is the owner's own, and no refusal was shown.
- **Gap:** counts a drop after the workout began unless the last known state was at rest (idle or ended): unknown counts. It lasts until the reconnect worked or the run ended. The remark is in the `disconnect` row's `detail` and in `summary`, so also in the messages and `workout-end`; no new column. Running time has the same gap; say so.

## Verification

**Commands** (the tests wait more than they compute; run these parts at the same time, at most three at once on this 4-core Mac):
- `uv run pytest --collect-only -q tests/test_window.py | grep :: | awk 'NR%2==0' | tr '\n' '\0' | xargs -0 uv run pytest -q`, and the same with `NR%2==1` -- expected: all pass
- `uv run pytest -q tests/test_panel.py tests/test_workout.py` -- expected: all pass
- then `uv run pytest -q tests/test_control.py`, `uv run pytest -q tests/test_belt_test.py`, and the remaining files -- expected: all pass, unchanged
- `git diff --stat <baseline> -- src/treadmill/{control,run,session,ble,terminal,simulator}.py` -- expected: empty

Scripts of your own that check or measure something should finish in about a minute. Run every test that applies, slow ones too; save time only by running independent parts side by side.

**Manual checks:**
- Render both windows offscreen at their smallest size: connected, lost, reconnecting, failed, connected again with a moving belt, silent. Look at each image.

## Auto Run Result

Status: built

**Summary:** The window always shows the state of the connection. A loss stands out in white on red, with the plug advice on yellow, old readings marked, and Start, Faster and Slower disabled; Stop stays enabled and is not remembered. Reconnect is a button, one attempt for each press. Afterwards the window says what the belt does and at which set speed. The CSV says where the distance has a gap. All 7 requirements are built. No real Bluetooth was used.

**Files changed:**
- `src/treadmill/panel.py` -- state of the connection, what a reconnect found, yellow texts that end when they are no longer true
- `src/treadmill/window.py` -- connection label, old readings, disabled buttons, Reconnect, headings
- `src/treadmill/workout.py` -- the gap in distance and running time
- `tests/test_panel.py`, `tests/test_window.py`, `tests/test_workout.py` -- tests for all of it
- `README.md` -- losing the connection in the window, and the gap
- the ticket tree -- a note for 3.5

**Review** (thorough, as pinned): 40 findings. Patched, by root cause: 0 high, 4 medium, 8 low. Deferred: none. Rejected: 25, each with its reason in `## Review Triage Log`.

**Follow-up review recommended: false.** Four medium entries were patched, but they leave no specific unverified risk: two were reproduced before and checked after the fix, and two only add tests.

**Verification:** on the final code all 1175 tests passed, run in eight parts. The protected source files and the terminal commands' tests have no difference from the baseline. Both windows were rendered without a screen at their smallest size (696 and 792 px high) in six states and looked right.

**Residual risks:**
- A real Bluetooth drop, how soon macOS reports it, a real reconnect and the look on the real display are untried until 3.5.
- With the longest reasons, the yellow text in the simulated window shrinks to about 11 px; it stays complete.
