---
title: 'The owner does a whole run from a window'
type: feature
ticket: 1
created: '2026-12-31'
status: done
baseline_revision: '8bdf334d05d5256d1160038bed1283d3a2390be5'
route: full
route_source: auto
risk: high
review: thorough
review_source: pinned
lenses_ran: [blind-hunter, edge-case-hunter, verification-gap, intent-alignment]
review_loop_iteration: 0
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/tickets/story-the-owner-does-a-whole-run-from-a-window.md'
warnings: [oversized]
deferred: []
---

<intent-contract>

## Intent

**Problem:** A run can only be driven from a terminal. The owner wants a window with the controls, the live readings and every message, in which Stop stays immediate even when the window itself is stuck.

**Approach:** A new command `treadmill window` opens a plain PySide6 window on a simulated treadmill. The existing `Run` is driven unchanged on a thread of its own; the window only passes keys to it and shows what it reports. All 12 requirements of the story (in `context:`) apply.

## Boundaries & Constraints

**Always:**
- The window never builds or writes a command; buttons and keys go in as the same keys that the terminal gives to `Run.conduct`.
- Nothing the window does or fails to do (busy, hidden, raising, gone) can hold up the thread that drives the treadmill.
- Tests run without a screen (`QT_QPA_PLATFORM=offscreen`), a person or Bluetooth.
- The terminal commands behave and print exactly as before, and never import PySide6.

**Never:**
- No way to reach the real treadmill (3.2): no `--real`, no `BleakLink`.
- No CSV, no distance (3.3); no Reconnect button or connection panel (3.4); no typed speed, pause, incline or packaging.
- No change to the cap, the start gate, the speed retries, how Stop is repeated and confirmed, or staying awake. `control.py` is not changed.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Whole run | Start, Faster, Slower, Stop buttons | START, speeds in 0.2 steps, STOP; "run is complete" | none |
| Space on a selected button or the message list | Space pressed | Stop asked for; the selected button is not pressed | none |
| Stop while connecting, or with no run or connection | Stop or Space | nothing sent, the window says so | advice about the plug |
| Stop, window flooded with messages | press | STOP is the next command, `since_stop_ms` < 500 | waiting speed is cancelled |
| Press delivered late by a busy window | event older than now | the recorded time counts from the press | implausible event time: use now |
| Window frozen 3 s, speed too high | no user action | STOP written as without a window; state asked all the while | none |
| Ctrl-C, kill, hangup, frozen window too | start sent | Stop sent, closes after confirmation, process ends | none |
| Close, nothing started | close | ends at once, no command sent, exit 0 | none |
| Close, treadmill stays "stopping" | close, then `y` or the button | stays open and says why; then closes, exit 1 | never lets go by itself, also after a hangup |
| Close, then the connection drops | drop before confirmation | closes by itself, exit 1, plug advice printed | none |
| Close while the connection is lost | close | ends, nothing sent, exit 1 | none |
| Window code raises during a run | slot, timer, paint or filter | Stop sent, error shown and printed, in the recording | a repeated error is reported once |
| New run | run over, stop confirmed by treadmill or owner | fresh run at the slowest speed, Start needed again | not at rest: start refused, says why |
| PySide6 missing | `treadmill window` | explains, exit 1; other commands work | none |

</intent-contract>

## Code Map

- `src/treadmill/session.py` -- `launch` makes the recording and calls `asyncio.run` (works off the main thread); it `print`s a RecordingError. `stop_on_signals` does nothing off the main thread. `_keys` takes any `Keyboard`: a context manager given `OnKey(key, at)`, callable from any thread; it also sets the standstill key. `conduct` connects, drives, stops, reports and disconnects.
- `src/treadmill/run.py` -- `Run`, `Readings`, `_connection` states. `owner_stop` is Ctrl-C; on a connected but unstarted run it DOES write Stop (`controller.stop_without_start`). `_terminal_closed` makes a later drop end the run instead of waiting for `r`. `controller.terminal_closed` leads to `let_go` after 60 s: never call it for a window.
- `src/treadmill/control.py` -- read only. `started_in_this_run`, `stop_begun`, `connected`, `stop_result`, `standstill_confirmed`, `request_stop(at, reason)`. `confirm_standstill` ignores presses timed before the offer.
- `src/treadmill/terminal.py` -- `KeyParser.feed(bytes, at)` has the held-key rule and the letters; the key constants; `run` shows how `launch` and `Run` are put together.
- `src/treadmill/cli.py` -- `cmd_run`: config, cap, and the simulated link (`LIKE_REAL`, `SIMULATED`, `_NOT_FOR_TOO_FAST`); reuse by extracting a small helper.
- `src/treadmill/simulator.py` -- one object can serve several runs: its ticker restarts on `connect`, its state stays.
- `tests/test_terminal.py` -- the `App` pattern for a whole process on a pseudo-terminal, with shortened times. `tests/test_run.py` -- `FAST` timeouts. `tests/conftest.py` -- refuses Bluetooth.

## Tasks & Acceptance

**Execution:**
- [x] `pyproject.toml`, `uv.lock` -- add `pyside6-essentials` with `uv add` -- the only new dependency.
- [x] `src/treadmill/session.py` -- give `launch` a way to send the RecordingError elsewhere, `print` by default -- the window must show it.
- [x] `src/treadmill/panel.py` -- new, without Qt: the run's thread, one `launch` per run, and a `Run` subclass with the window's ways to leave -- see Design Notes.
- [x] `src/treadmill/window.py` -- new, the only module that imports PySide6: the window, its keys, signals, errors and `run(...)`.
- [x] `src/treadmill/cli.py` -- `window` command with `--simulate`, `--recordings`, `--config`; imports `window` only when called, and explains a missing PySide6.
- [x] `tests/test_panel.py`, `tests/test_window.py` -- every matrix row and criterion; real processes for signals, a closed terminal and "nothing left running".
- [x] `README.md` -- a section on the window: opening, keys, leaving, going again, exit code.
- [x] `tests/test_control.py` -- repair `test_ctrl_c_again_while_stop_is_repeated`, a race in the test that failed the orchestrator's `uv run pytest -q` -- see the last Implementation Note. All other tasks are finished and committed: leave them alone.

**Acceptance Criteria:**
- Given any simulated treadmill that `run` offers, when it is opened in the window, then the commands written and how the run ends match the terminal run.
- Given the smallest window size and every state and warning, when it is laid out, then Stop is enabled, fully inside the window, larger than every other button, and alone in its colour and text.
- Given a run, when data arrives, then within 1 second the state, the set speed (labelled "set to"), the elapsed time and a waiting speed are shown, "unknown" where not known, and no distance anywhere.
- Given messages, when more come in than fit, then all can be scrolled back to, and reading earlier ones is not interrupted.
- Given a "PULL THE POWER PLUG" message, or a WARNING that advises the plug, when it comes up, then it stands out in full until the run has ended with its stop confirmed, by the treadmill or the owner.
- Given a treadmill that stays on "stopping", when the app offers the confirmation, then a separate button for it is there, and at no other time, and nothing else moves when it appears.
- Given a finished window, when the process ends, then no thread, `caffeinate` or process of the app is left.

## Implementation Notes

- New: `panel.py` (the run's thread, no Qt), `window.py` (all of Qt), the `window` command, `launch(complain=...)`. `control.py`, `run.py` and `terminal.py` are unchanged.
- `pyside6-essentials` is pinned to `>=6.11,<6.12`: 6.12 does not install on the owner's macOS 13.
- Added beyond the plan: 5 s after the run is over and disconnected, a window that still hangs is ended with exit code 1.
- The tests use a simulated latency of 0, because of DW-10 (a late "idle" answer can end a run with Stop). The implementer provoked it without the window in 20 of 300 runs with Start timed for it. It is already in the ledger.
- `test_session.py::test_caffeinate_runs_in_its_own_session...` failed once under load in the implementer's run, and passed in every later run.
- A note on 3.5 names what only the real display can show.
- Repair after the orchestrator's verification (1 failed, 933 passed): `test_ctrl_c_again_while_stop_is_repeated` counts the Stops with `since_stop_ms` against the presses, and allows one to be missing. Two can be, both rightly: the second press always comes before the first Stop is written, so one Stop serves both; and when the advice comes just after the last press, the plug is pulled before that Stop is written. Reproduced by firing the advice right after a press (8 pressed, 6 timed); by itself the test failed in 2 of 8 runs. `control.py` is right and stays unchanged. The repair must count exactly the presses seen to be written, with one more allowed only when the connection dropped during the last press, and must not merely widen the tolerance. The other checks of the test stay.
- From the review after that repair: what is said while leaving is printed as it comes, by the thread that also ends a hung window, and no longer only once the window is gone (as Design Notes, **Leaving**, still says).
- From the thorough follow-up review: an error in the window ends a run that has not started the belt with the error as its reason, through the controller's `_end`, and no longer as an unstarted leave (as Design Notes, **Errors**, still says). So the owner's Stop goes on working after it.

## Plan Change Log

## Review Triage Log

### 2026-12-31 — Review pass
- verdicts: 51 findings — high 1, medium 14, low 16, false 18, maybe-false 2
- findings:
  - *Blind Hunter*
  - `[medium]` `[patch]` an early end of the event loop leaves the confirmation dead — `run()` joined without handling events; it now processes them, tested in a real process
  - `[low]` `[patch]` a window that hangs for good on "stopping" can only be ended by force — true, nobody can confirm there; README now says that pulling the plug ends it
  - `[low]` `[patch]` `Button` can reuse an old press time — only `_clicked` cleared it; now cleared on release
  - `[medium]` `[patch]` the message about a treadmill on "stopping" is wrong in a window — Ctrl-C sends nothing for an unstarted run; `in_a_window` rewords it
  - `[medium]` `[patch]` other terminal wording reaches the window — same fix
  - `[false]` `[reject]` `STOP_NOT_SENT` is not highlighted — while connecting, the press ends the run, which clears warnings by the criterion itself; after a drop the message contains CANNOT_STOP, which is highlighted
  - `[low]` `[reject]` alerts are recognised by their text — the tests compare the alert with the real constants, so rewording those fails; passing a severity would change `control.py`, which is off limits
  - `[false]` `[reject]` the error text misleads while the connection is lost — it says Stop is sent if the treadmill is connected, which is right; sending by itself after a reconnect is forbidden by 2.4
  - `[low]` `[patch]` errors outside a run are not recorded — README now says "during a run"
  - `[low]` `[reject]` repeated errors with changing text are not suppressed — needs an error whose text changes each time; Stop has gone out by then, and another key adds machinery
  - `[low]` `[reject]` message storage has no limit — a run says few messages, and criterion 3 wants all of them kept
  - `[low]` `[reject]` no explanation without a display — nothing is connected or sent by then; the story asks this only of the terminal commands
  - `[low]` `[reject]` PySide6 is a mandatory dependency — one `uv sync` has to give the owner the window; the other commands work without it at runtime
  - `[low]` `[patch]` App Nap is not mentioned — README now asks to keep the window visible; 3.5 tries it
  - `[medium]` `[patch]` most of `heading()` is untested — direct test added
  - `[low]` `[patch]` an unconfirmed end gives no guidance — the heading now says what to do
  - `[false]` `[reject]` the plan file does not match its status — about the plan file only; filled in at finalize
  - *Edge Case Hunter*
  - `[low]` `[patch]` an unconfirmed Stop before a reconnect counts as closed unstarted — exit code 0 hid it; `earlier_trouble` now counts
  - `[high]` `[patch]` a window error after a reconnect sends Stop to a treadmill that is stopping — reproduced: Stop was written twice, which can start this belt; now left to the guard in `finish`, and the reproduction writes nothing
  - `[medium]` `[patch]` early end of the event loop — same as the first row
  - `[medium]` `[patch]` an error in `refresh` hides messages and the confirmation — these now come first
  - `[medium]` `[patch]` a `y` delivered over 10 s late is timed as now — limit raised to 600 s
  - `[medium]` `[patch]` a late Start or Faster is carried out — over 1 s old: not passed on, and the window says so
  - `[false]` `[reject]` the first auto-repeat counts as a second press — that is the terminal's documented rule ("one press, or two"), which criterion 5 asks for
  - `[low]` `[patch]` stale press time — same as Blind Hunter's
  - `[low]` `[reject]` repeated errors with changing text — same as Blind Hunter's
  - `[low]` `[reject]` a very long alert loses its beginning — only with error texts far longer than any known one; the advice at the end stays, and the message list has all of it
  - *Verification Gap*
  - `[medium]` `[patch]` the "within a second" test can pass without the window — escape removed, asserts on the label
  - `[medium]` `[patch]` old readings in the heading are not checked — direct test added
  - `[medium]` `[patch]` leaving during a reconnect attempt is untested — test added
  - `[medium]` `[patch]` the yellow of the warning is not checked — pixel test added
  - *Intent Alignment*
  - `[false]` `[reject]` conditional plug advice is not highlighted — a normal stop says it too; yellow on every stop would wear the warning out, and the criterion speaks of warnings
  - `[false]` `[reject]` the last advice is printed when a drop closes the window — criterion 8 has the window close by itself then
  - `[false]` `[reject]` leaving an unstarted run sends no Stop, unlike the terminal — criterion 8, last clause
  - `[false]` `[reject]` a run closed unstarted exits with 0 — not specified; documented
  - `[false]` `[reject]` an error before start also ends the run — sends nothing, and keeps a broken window from starting a belt
  - `[false]` `[reject]` New run is offered more widely than criterion 11 — only where nothing was started or stopped; the start gate still holds
  - `[false]` `[reject]` `y` and `r` are not always shown — each is shown when it does something
  - `[medium]` `[patch]` messages still say Ctrl-C — same as Blind Hunter's
  - `[false]` `[reject]` config and install problems go to the terminal — there is no window yet
  - `[false]` `[reject]` most simulations are compared below the window — the window adds no behaviour: it passes keys to the same `Panel`
  - `[false]` `[reject]` limits are not pressed in the window — same keys, same `Run`, tested in `test_run.py`
  - `[maybe-false]` `[reject]` Cocoa event times are not tested — would settle it: a press on the real display; if wrong, only the recorded time or a refused late press suffers (low); noted on 3.5
  - `[false]` `[reject]` the Space matrix replaces `panel.press` — the write is tested separately
  - `[false]` `[reject]` 500 ms is not tried in every state — Stop's path is the controller's, tested there
  - `[low]` `[patch]` the freeze test only sleeps — a window busy in Python is now tried too
  - `[false]` `[reject]` warnings are laid out against one state only — all areas have fixed heights, so states cannot interact
  - `[medium]` `[patch]` the yellow is not asserted — same as the Verification Gap's
  - `[maybe-false]` `[reject]` a real Cmd-Q is not tested — would settle it: Cmd-Q on the real display; Qt sends the Quit event that is tested (low); noted on 3.5
  - `[false]` `[reject]` `run` without PySide6 is tested only up to its refusal — every import has happened by then
  - `[low]` `[patch]` App Nap is not mentioned — same as Blind Hunter's

### 2026-12-31 — Review pass (follow-up)
- verdicts: 51 findings — high 0, medium 5, low 16, false 27, maybe-false 3
- findings:
  - *Blind Hunter*
  - `[false]` `[reject]` a held letter can count twice — carried: the terminal's documented rule ("one press, or two"), which criterion 5 asks for
  - `[low]` `[patch]` the plug warning is updated after code that could raise — true, though its text was still in the messages; it now comes right after the messages and the confirmation, asserted in the broken-display test
  - `[false]` `[reject]` closing while the connection is lost takes the warning away — carried: criterion 8 has the window close by itself then; the advice is printed
  - `[false]` `[reject]` `STOP_NOT_SENT` raises no alert, and alerts are recognised by wording — carried: no run is at stake then, or CANNOT_STOP is highlighted; the wording is held by tests, now also for the silent treadmill
  - `[false]` `[reject]` an old warning stays after the treadmill is heard again — criterion 3 keeps it in view until the run has ended; the messages say that the treadmill is heard again
  - `[low]` `[reject]` `press_time` trusts a timestamp of 0 in the first 10 minutes after a boot — no real event was shown to have none, a click without a mouse does not use it, and it needs another guard; a lagging clock is refuted for Python and is the Cocoa question on 3.5
  - `[low]` `[reject]` `_take` is not locked — needs a window that recovers in the very instant it is given up, 5 s after everything ended; the belt has stopped by then
  - `[low]` `[reject]` message storage has no limit — carried: a run says few messages, and criterion 3 wants all of them kept
  - `[false]` `[reject]` the rewording of terminal texts can silently stop working — each of the five phrases is asserted in full against the live messages in `test_messages_are_true_in_a_window`, so a change fails there
  - `[low]` `[reject]` PySide6 is a mandatory dependency — carried: one `uv sync` has to give the owner the window
  - `[false]` `[reject]` warnings are laid out against one state only — carried: all areas have fixed heights, so states cannot interact
  - `[low]` `[reject]` nothing is announced to VoiceOver — not asked for by the story, and the owner reads the window while walking; needs new code
  - *Edge Case Hunter*
  - `[low]` `[reject]` a mouse button held on Start for over 1 s is refused — true, but it fails on the safe side, says so and how to go on; telling it from a late click needs more state
  - `[low]` `[reject]` a click on the confirmation that spans a repeated offer is ignored — only when the 5 s repeat falls within the click; the button stays, and the next click works
  - `[false]` `[reject]` a held letter can count twice — carried: same as Blind Hunter's
  - `[low]` `[reject]` a timestamp of 0 soon after a boot — same as Blind Hunter's
  - `[low]` `[reject]` an error between two states of a run being launched is neither recorded nor ends it — start cannot have been sent yet; it is shown, printed and makes the exit code 1, and one that repeats ends the run
  - `[low]` `[reject]` repeated errors with changing text — carried: Stop has gone out by then, and another key adds machinery
  - `[low]` `[patch]` closed unstarted while the connection is lost gives 1, the README says 0 — 1 is what the matrix asks for; README corrected
  - *Verification Gap*
  - `[medium]` `[patch]` a late click or letter is not checked to keep its press time — tests added for Start and the confirmation, by letter and button; they fail when the time is replaced by now
  - `[medium]` `[patch]` closing during the first connection attempt is untested — test added, fails when that state is treated as a lost connection
  - `[medium]` `[patch]` nothing checks that leaving again sends Stop again — test added, fails when a second leave is ignored
  - `[low]` `[patch]` exit code 1 after an error outside a run is untested — test added, fails without `_failed`
  - `[medium]` `[patch]` the alert for a silent treadmill was tested with made-up text — test with a treadmill that really falls silent added, fails when the message is reworded
  - `[low]` `[patch]` a window whose refresh always fails is not checked to close by itself — case added, fails when `_tick` refreshes first
  - `[medium]` `[patch]` the headings after Stop and while closing are unchecked — four cases added, fail when "Run in progress" goes first
  - *Intent Alignment*
  - `[false]` `[reject]` a Start or Faster over 1 s late is refused, unlike the terminal — late delivery does not exist there; starting a belt when nobody expects it is the greater harm, and the README says so
  - `[false]` `[reject]` messages are reworded — "Ctrl-C leaves" is not true in a window; the message itself still reaches the owner
  - `[false]` `[reject]` advice without WARNING is not on yellow — carried: a normal stop says it too, and the criterion speaks of warnings
  - `[false]` `[reject]` the window's messages are not compared with the terminal's, one rewording untested — both take the same `say` of the same `Run`; all five rewordings are asserted
  - `[false]` `[reject]` a closed terminal is waited for without limit — criterion 8: open until the treadmill or the owner confirms, or the connection is lost
  - `[false]` `[reject]` an error before start also ends the run — carried: sends nothing, and keeps a broken window from starting a belt
  - `[false]` `[reject]` New run is offered more widely than criterion 11 — carried: only where nothing was started or stopped; the start gate still holds
  - `[false]` `[reject]` only the set speed is timed — all four readings come from one snapshot in one `refresh`
  - `[maybe-false]` `[reject]` native rendering is not tried — would settle it: a look on the real display (3.5); if wrong, it is looks only (low), since size, place and colour of Stop are set in the code and tested
  - `[false]` `[reject]` Start, Slower and the confirmation are no targets of the Space test — the filter of the whole app acts before any of them, whichever is selected
  - `[false]` `[reject]` `r` is not shown on a button — carried: it is shown when it does something
  - `[false]` `[reject]` the flood test covers one state, without many readings — carried: Stop's path is the controller's, tested there
  - `[maybe-false]` `[reject]` real event times are untried — carried: would settle it: a press on the real display; low if wrong; noted on 3.5
  - `[false]` `[reject]` criterion 7 has an absolute bound, and no native call that holds Python's lock — the bound is stricter than a comparison; the event loop gives the lock up, and the window makes only short calls
  - `[maybe-false]` `[reject]` Cmd-Q and the native close button are untried — carried: would settle it: trying them on the real display; low if wrong; noted on 3.5
  - `[low]` `[reject]` a window hung for good on "stopping" cannot end by itself — carried: nobody can confirm there; the README says that pulling the plug ends it
  - `[false]` `[reject]` an error without a connection is tested in the panel only — the window's part, calling `window_failed`, is the same in every state and tested
  - `[false]` `[reject]` the second run is not driven to Start in the window test — the button gives the panel the same key as in the first run; the panel test drives the second one to its end
  - `[false]` `[reject]` simulations are compared below the window — carried: the window adds no behaviour
  - `[false]` `[reject]` the real timeouts are not used through the window — they are `Run`'s defaults, which neither `window` nor `run` changes
  - `[false]` `[reject]` `run` without PySide6 is tested only up to its refusal — carried: every import has happened by then
  - `[false]` `[reject]` no test for "cannot open a screen" — the terminal commands never import PySide6, which is tested, so a screen cannot matter to them
  - `[low]` `[reject]` PySide6 is a mandatory dependency — carried: same as Blind Hunter's
  - `[false]` `[reject]` additions: a hung window is ended, the worst exit code, a note on 3.5 — the first serves "no part of the app is left running", the others are documented
  - `[false]` `[reject]` Faster and Slower are not run through the command — the command opens the same window in which all four buttons are tested

### 2026-12-31 — Review pass (after the repair of the flaky test)
- verdicts: 3 findings — high 0, medium 1, low 2, false 0, maybe-false 0
- findings:
  - *Quick*
  - `[low]` `[reject]` a Stop delivered over 5 s late raises the plug alarm before it is written, and the run counts as failed — reproduced with a press 6 s old; but the owner's Stop really did go unconfirmed for over 5 s, which is what the alarm says, and it errs on the safe side. It needs a window that hangs that long; avoiding it means changing `control.py`, which is off limits, or not counting from the press, which the matrix asks for
  - `[medium]` `[patch]` while leaving, a window that hangs shows no plug advice and no request to confirm, and the terminal got them only once the run was over — true, and on "stopping" that is never; they are now printed as they come, with a test in a real process that fails on the old code
  - `[low]` `[patch]` the README says that all advice about the plug stands on yellow — only warnings do; README corrected

### 2026-12-31 — Review pass (thorough follow-up)
- verdicts: 49 findings — high 0, medium 4, low 15, false 26, maybe-false 4
- findings:
  - *Blind Hunter*
  - `[low]` `[reject]` a held letter can count twice, and Qt would know which events are repeats — carried: the terminal's documented rule, which criterion 5 asks for
  - `[low]` `[reject]` an overlong warning loses its beginning — carried: the two longest real texts together fit whole at 15 px in the smallest window (measured)
  - `[false]` `[reject]` the warning can shrink to 9 px — measured in the smallest window: a single real warning is at 20 px, and two together at 15 or 16
  - `[false]` `[reject]` an alert goes on after a reconnect or once data returns — carried: criterion 3 keeps it in view until the run has ended; the messages say that the app is connected or hears again
  - `[false]` `[reject]` `STOP_NOT_SENT` raises no alert — carried: no run is at stake then, or CANNOT_STOP is highlighted
  - `[false]` `[reject]` alerts and rewordings depend on the wording — carried: tests hold both against the live messages
  - `[low]` `[patch]` an error before start is recorded as "you stopped it" — true; the run now ends with the error as its reason, asserted for both cases
  - `[low]` `[patch]` nothing says that Space needs the window in front — criterion 5 is about the window in front, but the README said "always"; README corrected
  - `[low]` `[reject]` messages from before leaving are lost if the window hangs — advice about the plug is repeated and then printed while leaving; printing the older ones needs more state, for a window that hangs
  - `[low]` `[reject]` the heading does not tell a run that never connected from one that ended — the message in view says why; needs another state
  - `[maybe-false]` `[reject]` nothing checks that Qt's clock is `time.monotonic()` — carried: would settle it: a press on the real display; low if wrong; noted on 3.5
  - `[low]` `[reject]` PySide6 is a mandatory dependency — carried: one `uv sync` has to give the owner the window
  - `[low]` `[reject]` message storage has no limit — carried: a run says few messages, and criterion 3 wants all of them kept
  - `[low]` `[patch]` `whole_run` in the tests can wait for ever — true; its last loop now has the deadline of the others
  - `[low]` `[patch]` the README does not say that a hung window is ended with exit code 1 — true; added
  - *Edge Case Hunter*
  - `[medium]` `[patch]` after a reconnect to a belt not yet known to run, an error in the window makes every later Stop press do nothing — reproduced: the next Stop came after 8 s, by the app's own retry (with the test's timeout), instead of at once. An error ended the run as an owner's leave, which switches the owner's Stop off. It now only ends the run; test added, for Space and for leaving
  - `[false]` `[reject]` an error while the connection is lost is not acted on after the reconnect — Stop is never sent by itself after a reconnect (2.4); the error is shown, and the owner is told that the belt is moving
  - `[low]` `[reject]` an error before the run's loop exists is neither recorded nor ends the run — carried: start cannot have been sent yet; it is shown, printed and makes the exit code 1
  - `[false]` `[reject]` the alert goes on after a reconnect — carried: same as Blind Hunter's
  - `[low]` `[reject]` Stop by VoiceOver does nothing after a lost mouse release — no way to lose the release was shown: Stop is never hidden or disabled; the mouse press itself had sent Stop; needs a guard
  - `[low]` `[reject]` a confirmation button hidden while held keeps its press time — only matters for a later click without a mouse, and the letter still works; needs another handler
  - `[false]` `[reject]` a run that started nothing loses its alert without a confirmed stop — criterion 3 says until the run has ended; there was no stop to confirm
  - *Verification Gap*
  - `[medium]` `[patch]` leaving after a reconnect, in a run that started the belt, is untested — test added; fails when only this connection is looked at
  - `[medium]` `[patch]` a second signal is never sent — test added; fails when the watcher reads once
  - `[medium]` `[patch]` the heading is unchecked for a lost or silent connection while stopping — three cases added; fail when "STOPPING" goes first
  - `[low]` `[patch]` the window's recording header is not compared — the first entries of window and terminal are now compared for every simulation; fails without `simulate`
  - *Intent Alignment*
  - `[false]` `[reject]` a late Start or Faster is refused, unlike the terminal — carried: late delivery does not exist there; documented
  - `[false]` `[reject]` messages are reworded — carried: "Ctrl-C leaves" is not true in a window
  - `[false]` `[reject]` milder plug advice is not on yellow — carried: the criterion speaks of warnings
  - `[false]` `[reject]` alerts stay when they no longer apply — carried: as criterion 3 says
  - `[low]` `[reject]` a window hung for good on "stopping" cannot end by itself — carried: nobody can confirm there; documented
  - `[false]` `[reject]` an error while disconnected sends no Stop — none can be sent; it is shown and recorded
  - `[false]` `[reject]` criteria 1 and 10 use synthetic events without a screen — the boundaries of the plan ask for tests without one; 3.5 has the real display
  - `[false]` `[reject]` only the set speed is timed — carried: all readings come from one snapshot in one `refresh`
  - `[false]` `[reject]` that a warning outlasts later messages is tested without Qt — the window shows `view().alert` as it is, which is tested
  - `[maybe-false]` `[reject]` native fonts and controls are not tried — carried: would settle it: a look on the real display (3.5); looks only (low)
  - `[false]` `[reject]` no test clicks the Stop button without a connection — it gives the panel the same key in every state, and that key is tested there
  - `[false]` `[reject]` Space is tested with built events — the filter acts on the same Qt events; the Mac keyboard is for 3.5
  - `[maybe-false]` `[reject]` real event times are untried — carried: same as Blind Hunter's
  - `[false]` `[reject]` the flood covers one state — carried: Stop's path is the controller's, tested there
  - `[false]` `[reject]` criterion 7 has an absolute bound — carried: stricter than a comparison
  - `[maybe-false]` `[reject]` a real Cmd-Q is untried — carried: would settle it: Cmd-Q on the real display; low if wrong; noted on 3.5
  - `[false]` `[reject]` errors are injected — there is no other way to test an unexpected one; slot, timer, filter and paint are covered
  - `[false]` `[reject]` parts of criterion 11 are tested on the panel — carried: the button gives the panel the same request
  - `[false]` `[reject]` simulations are compared below the window, `link-drops` with a later drop — carried: the window adds no behaviour; the later drop leaves time for the keys in both
  - `[false]` `[reject]` `run` without PySide6 is tested only up to its refusal — carried: every import has happened by then
  - `[false]` `[reject]` "no screen" is shown indirectly — carried: what is never imported cannot matter
  - `[false]` `[reject]` a test in `test_control.py` was rewritten — the repair of the flaky test; the code it tests is unchanged
  - `[false]` `[reject]` the note on 3.5 does not name native fonts — 3.5 uses the real window, where they are seen anyway

## Design Notes

**Thread.** `Panel` runs `session.launch` once per run on a NON-daemon thread, then waits for "new run" or "leave". Its `Keyboard` stand-in only keeps the `OnKey` it is given, so `press(key, at)` from any thread is exactly a terminal key. A lock guards that `OnKey`, the loop and the leaving flag, so an action can neither be lost between runs nor hit a closed loop. With no `OnKey`, a press says that there is no connection and nothing was sent; Stop adds the plug advice. Messages go into a queue and readings are an immutable snapshot; the window polls both with a timer (about 50 ms), a limited batch at a time, so no Qt call is made off the main thread.

**Leaving** (close, quit, every signal; on the run's loop):
- connection lost or reconnecting: `leave()`.
- start sent, or Stop already begun: set `_terminal_closed` (a drop then ends the run), then `owner_stop(at)`. A Stop that the owner asked for before start is thus also followed to its end.
- otherwise: clear `controller.stop_without_start`, then `owner_stop(at)`: ends without writing.

Leaving before the run exists must prevent connecting. Exit code: the worst of the runs, a run closed unstarted counting as 0. What is said while closing is printed after the window is gone, so a final plug advice is not lost.

**Signals.** Python runs handlers only when the main thread gets to it, which a frozen window prevents. So install handlers that do nothing for `session.STOP_SIGNALS`, and have a small thread read `signal.set_wakeup_fd`'s socket and call `panel.leave(now)`. Tried: it reacts in 14 ms while the main thread is blocked.

**Errors.** `sys.excepthook` receives errors from slots, timers, event filters and paint (tried with 6.11.3; PySide repeats and nests the text, so compare by type and innermost message). Order: first stop, then record (`window-error`, with the traceback), then show, then print on another thread, since a paused terminal blocks. Use `request_stop(at, reason)` when start was asked for or sent; otherwise end the run as an unstarted leave does. If `app.exec()` ends or raises early, `finally` leaves, prints further messages, and joins the thread.

**Input.** One application-wide event filter. Space (and no-break space) with any modifier: pass Stop on first, then swallow press and release. Letters without Ctrl/Cmd/Alt: `KeyParser`, and nothing that contains Esc. Stop acts on mouse DOWN, with any mouse button; the others on click, timed from their press. Press time: `event.timestamp()` in ms is the clock of `time.monotonic()` on macOS; use it when 0 to 10 s old, else now. `closeEvent` ignores the event first, and only accepts once the panel is done; `quitOnLastWindowClosed` is off.

**Keys and texts.** `r` still works as in the terminal, because the messages name it; there is no button for it. New run has a button only, away from Start so that a double click cannot start the belt, enabled when the last run's stop was confirmed or it neither sent start nor Stop. Runs reuse the same link, so a treadmill left "stopping" still is, and Start is refused.

**Layout**, top to bottom: simulated notice; status heading (connecting, running, old readings, closing and why, ended); large readings; warning area with reserved height; Start, Faster, Slower; Stop over the full width; confirmation button (keeps its space when hidden) and New run; messages.

## Verification

**Commands:** (independent, run side by side)
- `uv run pytest -q tests/test_panel.py` -- expected: all pass
- `uv run pytest -q tests/test_window.py` -- expected: all pass
- `uv run pytest -q tests/test_terminal.py tests/test_cli.py` -- expected: all pass, unchanged
- `uv run pytest -q tests/test_run.py tests/test_session.py tests/test_recording.py tests/test_config.py tests/test_devices.py tests/test_gatt.py tests/test_ble.py tests/test_ftms.py tests/test_fitshow.py tests/test_fitshow_status.py` -- expected: all pass
- `uv run pytest -q tests/test_control.py` and `uv run pytest -q tests/test_belt_test.py` -- expected: all pass
- `git diff --stat <baseline> -- src/treadmill/control.py` -- expected: empty

**Manual checks:**
- Render the window offscreen to an image at its smallest size, in a run and with a warning, and look at it.

## Auto Run Result

Status: built

**Summary:** `treadmill window` opens a window that drives a whole run on a simulated treadmill. The run has a thread of its own, so Stop and the app's own safety stops do not depend on the window. All 12 requirements are built. This session gave the finished change a fresh, thorough review and fixed what it found, including one fault in Stop.

**The fault in Stop:** after a reconnect to a belt not yet known to run, an error in the window's own code sent Stop once, but switched off the owner's Stop for the rest of the run. A further press or Ctrl-C did nothing, and only the app's own retry sent Stop again. Reproduced in a test, and fixed: each now sends Stop again at once.

**Files changed in this session:**
- `src/treadmill/panel.py` -- an error in the window ends the run with that reason, and leaves the owner's Stop working
- `tests/test_panel.py` -- tests for that and for leaving after a reconnect; recording headers compared; a deadline in a helper
- `tests/test_window.py` -- tests for a repeated signal, and for the heading when the connection is lost or silent while stopping
- `README.md` -- Space needs the window in front; a hung window is ended with exit code 1

**Files of the whole change:** also `src/treadmill/window.py`, `src/treadmill/cli.py`, `src/treadmill/session.py`, `pyproject.toml`, `uv.lock`, `tests/test_control.py`, and a note on 3.5 in `story-the-owner-does-a-full-workout-from-the-window-on-the-real-tr.md`.

**Review of this pass** (thorough, as pinned): 49 findings. Patched: 0 high, 4 medium, 5 low. Deferred: none. Rejected: 40, each with its reason in the last entry of `## Review Triage Log`. The patches were made in the main session, because this run had no implementing subagent.

**Follow-up review recommended: false**: no high finding was patched.

**Verification:** on the final code `uv run pytest -q` gave 938 passed. The groups of `## Verification` passed too: panel 42, window 83, terminal and cli 73, run and the small modules 348, control 208, belt test 184. Each new test was seen to fail on the fault it is for. `control.py` has no difference from the baseline. The window was rendered without a screen at its smallest size, in a run and with a warning, and looked right.

**Residual risks:**
- The window was never opened on the real display: real event times, Cmd-Q and App Nap are for 3.5.
- On a treadmill that stays on "stopping", a window that hangs for good can only be ended by pulling the plug. The README and the terminal say so.
- Holding the mouse button down on Start or Faster for over a second counts as a late press and is refused.
- DW-10 can still end a run with Stop right after Start. It fails on the safe side.
