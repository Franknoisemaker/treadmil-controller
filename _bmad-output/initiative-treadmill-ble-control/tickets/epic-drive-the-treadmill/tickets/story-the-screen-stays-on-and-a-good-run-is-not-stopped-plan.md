---
title: 'The screen stays on and a good run is not stopped'
type: feature
ticket: '9'
created: '2027-01-01'
status: done
baseline_revision: '3949137b3def87d21441ba39846f253937fd758a'
route: 'full'
route_source: 'auto'
risk: 'high'
review: thorough
review_source: pinned
lenses_ran: [blind-hunter, edge-case-hunter, verification-gap, intent-alignment]
review_loop_iteration: 0
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/story-the-screen-stays-on-and-a-good-run-is-not-stopped.md'
warnings: ['oversized']
deferred: []
---

<intent-contract>

## Intent

**Problem:** The app keeps the Mac awake during a run but lets its screen go dark and lock, so the first press of Stop may only wake the screen. And an "idle" answer that the treadmill sent before Start can arrive after the first set speed above 0; the app then ends a good run with Stop (DW-10).

**Approach:** Keep the screen on as well, over the same span in which the Mac is already kept awake, and warn when that fails. Count "idle" or "ended" as the end of a run only once the treadmill has reported a countdown or running, or when it still reports it 2 seconds after the first set speed above 0.

## Boundaries & Constraints

**Always:**
- The screen is kept on from connecting until the run or belt test has ended and the treadmill is disconnected, in terminal and window, simulated and real, also while the connection is lost or Stop is unconfirmed.
- Normal sleep returns when the app ends in any way, also by SIGKILL.
- A failure to keep the screen on never stops, delays or fails a run, nor its Stop.
- The treadmill's own end of a run is still answered with Stop: at once, or at the latest right after the 2 seconds.

**Never:**
- Connect to the real treadmill or use real Bluetooth, in the build or a test (epic C4). Never run anything with `--real`.
- Change how Stop is sent, repeated and confirmed, the cap, the start-speed gate, taking over a moving belt after a reconnect, or the other automatic Stops (paused, error, safety key, "stopping", too fast, speed not reported).
- Change the Mac's settings. Handle a closed lid, an owner who locks the Mac, or a hidden window.
- Window design (3.6) or the real workout (3.5).
- Edit ticket files, `tickets.toml`, `deferred-work.md` or `docs/hardware/`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Screen kept on | run or belt test under way | macOS lists an assertion against display sleep and one against system sleep for the app | — |
| App ends or is killed | any way, SIGKILL too | both assertions are gone | — |
| Cannot keep it on | `caffeinate` missing, or ends at once | one warning: the screen may go dark and the first press of Stop may then be lost; the Mac may sleep | the run goes on |
| Late report | start sent, set speed above 0 seen, neither countdown nor running yet, then "idle" or "ended" within 2 s; then running | no Stop, the run goes on | — |
| Late report, then silence | as above, but no state report after it | no Stop because of that report | — |
| Real end | countdown or running reported, then "idle" or "ended" | Stop at once | — |
| Never active | neither was reported; "idle" or "ended" still reported 2 s after the first set speed above 0 | Stop then, without waiting for the next regular question | — |
| Set speed back to 0 | as the row above, speed 0 again meanwhile | the same Stop | — |
| No set speed yet | start sent, "idle", set speed 0 | no Stop, as today | — |
| "Stopping" after a set speed above 0 | neither countdown nor running reported | Stop at once, as today | — |

</intent-contract>

## Code Map

- `src/treadmill/session.py` -- `keep_awake` runs `caffeinate -i -w <pid>` in its own session, warns when it cannot start or has ended after 1 s, and terminates it afterwards. `conduct` holds it around everything from connecting to `close`, over drops too, for runs, belt tests and the window (`panel._main` -> `Run.conduct`). So only the flags and texts change, not the span.
- `src/treadmill/control.py` -- `Controller._on_state` ends the run on `STOP_ACCEPTED` states when `was_active`; `_on_speed` sets `was_active` at the first set speed above 0; `_take_over` sets it too. `was_active` is also read by `session._outcome` and `_report` ("never active"): leave its meaning. `_ask_now` has the state asked at once; `_lost` ends the run and sends Stop. `AT_REST` = idle, ended; `STOP_ACCEPTED` adds "stopping". `finish` and `_end` show where timers are cleared.
- `tests/test_session.py` -- keep-awake tests, marked `keeps_awake`; elsewhere `conftest.py` replaces `keep_awake`. One asks `pmset -g assertions`.
- `tests/test_run.py` -- `scenario`, `Stage`; `test_the_mac_is_kept_awake_from_connecting_until_stop_is_confirmed`; reconnect tests. `tests/test_belt_test.py` -- belt tests.
- `tests/test_window.py` -- `App` runs the real command with a stand-in `caffeinate`.
- `tests/test_control.py` -- `Rig`, `QUIET`, `status`, `data`, `started`; section "the treadmill ends the run by itself".
- `README.md` -- "The Mac stays awake", near line 119.

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/session.py` -- keep the display on too; the warning names the dark screen, the lost first press of Stop, and sleep -- R1 to R3 of the story.
- [x] `src/treadmill/control.py` -- a resting state counts as an end as the matrix says; the 2 seconds are a constructor argument like the other times -- R4, R5.
- [x] `tests/test_session.py` -- both assertions while kept awake, none afterwards, none after SIGKILL of the app's process; flags; warning texts.
- [x] `tests/test_run.py`, `tests/test_belt_test.py`, `tests/test_window.py` -- the span: run (also while lost and reconnecting), belt test, window.
- [x] `tests/test_control.py` -- every row about reports. Change existing tests only where the matrix changes behaviour.
- [x] `README.md` -- what is kept on, when, and the warning; when a resting report ends a run.

**Acceptance Criteria:**
- Given a simulated run or belt test, when it connects, loses its connection, or waits for Stop's confirmation, then the screen is still kept on, and it is let go only after disconnecting.
- Given a Mac without a working `caffeinate`, when a run begins and the owner presses Stop, then Stop is written within 500 ms and the run ends as usual.
- Given the default settings, then the time in the "never active" row is 2 seconds.

## Implementation Notes

- `caffeinate -d -i -w <pid>`, over the span that `session.conduct` already had. The time of the "never active" row is the constructor argument `late_rest_time`.
- By this change the ledger entry DW-10 (late "idle") looks settled; the ledger itself was not edited.
- `test_a_speed_alone_marks_the_belt_as_active` became `test_after_a_speed_alone_any_other_end_ends_the_run_at_once`, which covers more ends.
- `test_four_ctrl_c_on_a_treadmill_that_a_repeated_stop_restarts` failed once (exit 1 instead of 0) while all suites ran together during implementation. It did not fail again in 44 loops with the change, 44 without it, or any later full run. The cause is not known.
- `test_a_write_that_will_not_unwind_delays_stop_only_briefly` (existing) failed once, 526 ms against 350 ms, while four extra loops ran beside the suites.

## Plan Change Log

## Review Triage Log

### 2027-01-01 — Review pass
- verdicts: 32 findings — high 0, medium 3, low 15, false 14, maybe-false 0
- findings:
  - Blind Hunter
  - `[false]` `[reject]` A report from before start that arrives after the 2 seconds still ends the run — that is requirement 5 as written: "idle" that still comes after 2 s counts. Answers took about 0.1 s in the recordings, and they carry no id, so a check on `_answered` could not tell an old one either.
  - `[false]` `[reject]` Ignored reports and the end of the time leave no trace — every report on `fff1` is recorded with its time as `answer`, and a Stop by this rule is recorded with its reason.
  - `[low]` `[patch]` The warning advises only to keep the Mac awake — confirmed; it now says to keep the screen on.
  - `[low]` `[patch]` README promises a warning whenever `caffeinate` does not work, but it is checked once, after 1 s — confirmed; the README now says "when the run begins", as requirement 3 does. Repeated checks were not added: nothing ends `caffeinate` in everyday use.
  - `[medium]` `[patch]` The bound `< 0.19` in the never-active test leaves 40 ms — confirmed; replaced by a check that the timer is the same object.
  - `[low]` `[patch]` No late report goes through a whole run — confirmed; `test_a_run_survives_a_late_resting_report` added.
  - `[low]` `[patch]` Paused, error and safety key are not tested after a set speed alone — confirmed; added as parameters.
  - `[false]` `[reject]` A drop while the timer is pending could leave it — `on_drop` always goes through `_end`, which clears it, and `_time_late_rest` does nothing once the run has ended.
  - `[low]` `[reject]` The SIGKILL test kills a small script, not the app — it holds the same `keep_awake`, and the release hangs on `caffeinate -w` alone. Checked by hand with a real `treadmill run`, killed: both assertions gone.
  - `[low]` `[patch]` The SIGKILL test lacks the marker `keeps_awake` — confirmed; added.
  - `[low]` `[reject]` The stand-in `keep_awake` in two tests has no `try/finally` — these tests check the order on ways out without an exception; the real one's `finally` is older than this change and unchanged.
  - `[false]` `[reject]` The plan's tasks and notes are not filled in — about the plan file, not the code; filled in when finishing.
  - `[false]` `[reject]` Nobody is told that DW-10 is settled — no defect in the code; noted under Implementation Notes.
  - Edge Case Hunter
  - `[false]` `[reject]` An answer to a question from before the 2 s arrives after them — same claim as the first finding above, same refutation.
  - `[low]` `[patch]` `caffeinate` ending later than 1 s gives no warning, against the README — same as the README finding above, same fix.
  - `[medium]` `[patch]` The bound `< 0.19` can fail under load — same as above, same fix.
  - `[low]` `[patch]` The window test checks `caffeinate` about 0.4 s before the run is over — confirmed; that assertion was removed, because `test_run.py` covers the unconfirmed Stop without a race.
  - Verification Gap
  - `[medium]` `[patch]` "The time does not begin again" is pinned only by a 40 ms window — as filed; same fix as above.
  - Intent Alignment
  - `[low]` `[reject]` "Running" on `2ad3` or `2ada` only: Stop waits for the 2 s instead of coming at once — real, and deliberate: requirement 4 allows no Stop for a late report, and such a "running" does not show that an "idle" on `fff1` is new. The state is asked right after start, so it takes lost answers, and then costs at most 2 s.
  - `[false]` `[reject]` "Idle", then silence: no Stop — requirement 5 says "still reports".
  - `[false]` `[reject]` A report from before start after the 2 s ends the run — as the first finding.
  - `[low]` `[patch]` `caffeinate` ending later is not reported — as the README finding, same fix.
  - `[false]` `[reject]` No test sees a lit screen, the screen saver or the lock — the story gives that to the owner's 11 minutes; the tests read what macOS itself lists.
  - `[false]` `[reject]` The run and belt tests use a stand-in for `keep_awake` — they show the span; the real hold is shown with `pmset`, and by hand for a whole run.
  - `[false]` `[reject]` The window test uses a stand-in `caffeinate` — it shows the flags, the process id and the span; the flags are proven with `pmset`.
  - `[false]` `[reject]` Real runs are covered only through the shared path — constraint C4 demands it.
  - `[low]` `[reject]` Release after a kill is shown with a script — as above, same evidence.
  - `[low]` `[reject]` The warning is not tested in the window or a belt test — both pass the same `say` to the same `conduct`; no separate code could lose it.
  - `[low]` `[patch]` No late report goes through a whole run — as above, same fix.
  - `[false]` `[reject]` The real end is mostly tested on `Controller` — the rule lives there, and a run-level test exists too.
  - `[low]` `[patch]` README does not say that countdown and running count on `fff1` only — confirmed; it names the channel now.
  - `[false]` `[reject]` DW-10 is still open in the ledger — as above.

## Design Notes

- **Which reports count as countdown or running:** those on `fff1`, as today, not those on `2ad3`/`2ada`. The story's late report comes on `fff1` and can be overtaken by another channel, so a "running" from there does not show that an "idle" on `fff1` is new. On `fff1` itself the order holds. When only the other channels said running, the 2 seconds apply.
- **The 2 seconds:** counted from the first set speed above 0 after start, once per connection. Only a resting report that arrives after them counts. When they are over and neither state was reported, ask for the state at once, else Stop could come a second later. This must not write a question once the run has ended, so that Stop's sequence stays as it is.
- **Flags:** `-d` and `-i` together: one process, so both end with the app through `-w`. `-d` also holds back the screen saver, and with it the lock that follows. No `-u`: that would switch a dark screen on.

## Verification

**Commands** (one after another they take 8 minutes, so start all four at the same time, in one call; while working, run single tests):
- `uv run pytest -q tests/test_control.py` -- expected: all pass
- `uv run pytest -q tests/test_belt_test.py` -- expected: all pass
- `uv run pytest -q tests/test_window.py` -- expected: all pass
- `uv run pytest -q --ignore=tests/test_control.py --ignore=tests/test_belt_test.py --ignore=tests/test_window.py` -- expected: all pass

**Manual checks:**
- Start `uv run treadmill run` in a pseudo-terminal and read `pmset -g assertions` during and after it. The owner's 11-minute check with an untouched Mac follows after the build.

## Auto Run Result

Status: built

**Summary:** The screen now stays on, and the Mac awake, from connecting until a run or belt test has ended and the treadmill is disconnected. If that cannot be done, the app warns that the screen may go dark and the first press of Stop may be lost. A late "idle" or "ended" from before Start no longer ends a good run: such a report counts once the treadmill has reported a countdown or running, or when it still comes 2 seconds after the first set speed above 0.

**Files changed:**
- `src/treadmill/session.py` — keeps the display on too; new warning.
- `src/treadmill/control.py` — when "idle" and "ended" count as the end of a run.
- `README.md` — both behaviours.
- `tests/test_session.py`, `tests/test_control.py`, `tests/test_run.py`, `tests/test_belt_test.py`, `tests/test_window.py` — every matrix row.

**Review:** 32 findings from four reviewers. Patched: 8 entries (high 0, medium 1, low 7), covering 13 findings. Deferred: none. Rejected: 19 findings; each has its reason in the triage log.

**Follow-up review:** not recommended; one medium entry was patched, and it was in a test.

**Verification** (after the patches):
- All 1204 tests passed, in six parallel parts: control 227, belt test 188, window 153, panel and terminal 151, the rest 485.
- `uv run treadmill run` (simulated) in a pseudo-terminal: `pmset` listed `PreventUserIdleDisplaySleep` and `PreventUserIdleSystemSleep` during the run, and neither after a normal Stop (exit 0) or after SIGKILL.

**Residual risks:**
- Nobody has watched the screen stay on yet: the owner's 11 minutes with an untouched Mac are still to do. Start the app anew for it, because an app that was already open still uses the old code.
- If `caffeinate` is ended by something else later than 1 second into a run, there is no warning.
- Two timing tests failed once each under load; see Implementation Notes. One of them is unexplained.
