---
title: 'The owner connects the window to the real treadmill'
type: feature
ticket: 2
created: '2026-12-31'
status: done
baseline_revision: 'cebd3bf732931e940b3f45cc2f130eb8b1f66d20'
route: full
route_source: auto
risk: high
review: thorough
review_source: pinned
lenses_ran: [blind-hunter, edge-case-hunter, verification-gap, intent-alignment]
review_loop_iteration: 0
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/tickets/story-the-owner-connects-the-window-to-the-real-treadmill.md'
warnings: [oversized]
deferred: []
---

<intent-contract>

## Intent

**Problem:** `treadmill window` can only drive a simulated treadmill. The owner has to find, pick and confirm the real one in the window, with the same safeguards as `treadmill run --real`.

**Approach:** `treadmill window --real` opens the same window with a stage before the run: scan, pick, safety conditions, typed confirmation. Only then does the existing run connect, unchanged. All 7 requirements of the story (in `context:`) apply.

## Boundaries & Constraints

**Always:**
- Without `--real` the window is as it was: simulated, with no way to reach a real device.
- The check of the confirmation is in `Panel`, not only in a widget: no link is made without the exact text for a device of the latest finished scan.
- The window thread never waits for Bluetooth. Scan and run share the panel's one thread, so they can never overlap.
- Stop is visible and enabled at every stage. Whenever a run exists, Space is Stop, wherever the focus is.
- Conditions, details and confirmation text are the very constants and helpers that `run --real` uses, not copies.
- Tests use stand-ins only, without a screen.

**Never:**
- No real Bluetooth, and never start `treadmill window --real` without stand-ins, not even to look at it.
- No change to what the terminal commands print, ask or choose. `control.py`, `run.py`, `session.py` and `ble.py` stay as they are.
- No `--name` or `--index` for the window, no remembered device or confirmation between openings, no connecting by itself.
- No Reconnect button or connection panel (3.4), no CSV or distance (3.3).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Default | `window` | simulated; notice and title say SIMULATED | none |
| Real | `window --real` at a terminal | notice and title say REAL; the first scan begins by itself | none |
| No person | `--real`, stdin or stdout is no terminal | refuses as `run` does, exit 1; no window, no scan | none |
| `--real --simulate x` | both | refuses, exit 1 | none |
| Devices found | scan ends | name ("(no name)" if none) and address of each; likely ones marked and first; none selected | none |
| Only other devices | none is likely | listed and pickable; says that none looks like a treadmill, and what to check | none |
| Nothing found | empty scan | says so and what to check; Scan again works | none |
| Bluetooth off / not allowed / none | bleak raises its not-available error | a plain sentence for each, with what to do; Scan again works | any other error: its text and general advice |
| Scan never answers | the macOS permission question is open | the window responds, and says to allow it; given up 30 s after the scan time | as an error |
| Wrong text | "", other case, extra space | nothing connects; says so; can type again | none |
| Right text | exact | one connection to that address; the stage closes | none |
| Scan again with a device picked | rescan | choice and typed text are gone | an older device is refused |
| Connecting fails | link raises, or channels missing | heading says "not connected" and why; try again (no typing) or pick another | the other one needs the text again, as does the same one picked again |
| Close, signal or quit | scanning, confirming or connecting | the app ends at once, nothing sent, exit 0 | none |
| Stop or Space, no run | any stage before | says that nothing is connected, sends nothing | none |
| Space in the text field | confirming | types a space | none |
| New run after a confirmed stop | same treadmill | connects, no scan, no text; START only after Start | none |
| Stop not confirmed | run over | neither New run nor another treadmill | as before |

</intent-contract>

## Code Map

- `src/treadmill/panel.py` -- `Panel._work` loops over runs on one non-daemon thread and waits on `_decided`; `_link` is fixed today. `View`/`RunView` are immutable snapshots: give new fields defaults, since tests build them by position. `can_go_again` already means "settled". `leave` posts to the run's loop, and a run made after leaving never connects (`_main`, `left`): the scan needs the same race-free pattern. A run that never connected still has `run.connecting` True when over; its reason is the `outcome` of the `end` record, seen in `_main.note`. `NOTHING_YET` (no recording) is "connecting" too, with no reason.
- `src/treadmill/window.py` -- `Window.__init__` layout, `refresh`, `heading`, `_filtered`/`_key_pressed` (application-wide filter: Space and letters), `run(link, ...)`. `Fitted` is fixed-height text that shrinks.
- `src/treadmill/cli.py` -- `cmd_window`, `cmd_run`, `_at_a_terminal`, `_confirm_real`, `RUN_SAFETY_CONDITIONS`, `CONFIRMATION`, `CLOSE_OTHER_APPS`, `_run_details(cap)`, `_prefixes`, `common` (`--timeout`). `window` must not import `cli`; `cli` passes things in. Tests replace `cli.scan`, `cli.BleakLink` and `cli._at_a_terminal`, so look them up when called.
- `src/treadmill/devices.py` -- `scan` sorts likely first; `is_treadmill_name`; `Device` is frozen. Imports bleak only inside functions.
- `src/treadmill/ble.py` -- read only. `BleakLink(address)` can connect again after `close`, also on a new event loop.
- `src/treadmill/run.py` -- read only. `CHECK_BEFORE_RECONNECT` is the advice for a failed connection.
- `.venv/.../bleak/exc.py` -- `BleakBluetoothNotAvailableError.reason`: `POWERED_OFF`, `DENIED_BY_USER`, `DENIED_BY_SYSTEM`, `DENIED_BY_UNKNOWN`, `NO_BLUETOOTH`, ... Its `str()` is a tuple; use `args[0]`.
- `tests/test_panel.py` (`Driven`, `FAST`), `tests/test_window.py` (`Shown`, `APP`/`App` for whole processes, `test_the_command`, which now asserts that `--real` is unknown), `tests/test_belt_test.py:660` (a staged `--real`), `tests/conftest.py` (refuses Bluetooth).

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/devices.py` -- turn a scan error into a sentence with what to do.
- [x] `src/treadmill/panel.py` -- the stage before a run, without Qt: scan, results, the gate, another treadmill -- see Design Notes.
- [x] `src/treadmill/window.py` -- show that stage, the real notice and title, a failed connection, and the button for another treadmill; let the text field have its keys.
- [x] `src/treadmill/cli.py` -- `window --real` and `--timeout`, the refusals, and passing in the constants; update docstring and help.
- [x] `tests/test_devices.py`, `tests/test_panel.py`, `tests/test_window.py` -- every matrix row and criterion, by the real buttons and keys where a person would use them; whole processes for leaving while scanning, confirming and connecting.
- [x] `README.md` -- opening the window for the real treadmill, each step, when Space is no Stop, the exit code after a failed connection.

**Acceptance Criteria:**
- Given `window --real` with stand-ins for scan and link, when the owner scans, picks, types the text, starts, changes speed and stops with the window's own widgets, then the commands are those of the same run in the terminal.
- Given the confirming stage, when it is shown, then it holds the full text of `RUN_SAFETY_CONDITIONS`, the device's name and address, and every line of `_run_details(cap)`, readable without being cut at the smallest window size.
- Given any stage before the confirmation, when the owner presses any other button or key, then no link is made.
- Given a connection, when it is under way and then works, then the window says "Connecting" and then "Connected".
- Given any stage at the smallest size, when it is laid out, then Stop is enabled, fully inside the window and larger than every other button, and the window is at most 800 px high.
- Given the terminal commands, when their existing tests run, then these pass unchanged.

## Implementation Notes

- New in `panel.py`: `RealTreadmill`, `ScanView`, `scan_again`, `another_treadmill` and `connect(device, typed)`, the only way to a real link. New in `window.py`: `Stage` (list, confirmation). `control.py`, `run.py`, `session.py` and `ble.py` are unchanged.
- The real window is at least 640 x 792, so that the conditions fit without scrolling; the simulated one keeps its size.
- The simulated window now also says "Not connected" for a run that never connected.
- Two refusals repeated in `cli.py` became constants, with the same wording.
- `test_a_warning_of_any_length_keeps_its_end` (from 3.1) failed under load: it timed 0.18 s of work by the wall clock, with a limit of 0.5 s, and took up to 1.1 s on a busy Mac. Baseline and new code need the same CPU time. It now measures the thread's CPU time, with the same limit.
- A note on 3.5 names what only real Bluetooth can show.

## Plan Change Log

## Review Triage Log

### 2026-12-31 — Review pass
- verdicts: 40 findings — high 0, medium 7, low 11, false 21, maybe-false 1
- findings:
  - *Blind Hunter*
  - `[medium]` `[patch]` a long device name can hide which treadmill is confirmed — `Fitted` cuts from the beginning; the name is now shortened in `shown_name`, for the list and the confirmation
  - `[false]` `[reject]` an exception inside `scan_problem` ends the app — bleak was imported by the scan already, and its not-available error always has its message and reason
  - `[false]` `[reject]` bleak has no minimum version — `uv sync` installs the locked 3.1.0, which has these classes
  - `[false]` `[reject]` cancelling a scan could hang — bleak's `stop_scan` on macOS only calls `stopScan()` and waits for nothing
  - `[low]` `[reject]` the connected window does not name the device — the story asks which of the two kinds it drives; needs another view field
  - `[low]` `[reject]` recordings do not name the device — nor do those of `run --real`; the owner has one treadmill
  - `[low]` `[reject]` `--timeout` is not validated — the same option of `run` is not either; only a senseless value is affected, and the window can still be closed
  - `[false]` `[reject]` `--timeout` without `--real` is ignored — so it is for `run`, and the README says "as for `run`"
  - `[low]` `[reject]` the list cannot be completed by keyboard alone — the window is used with a mouse, and Space has to stay Stop; needs more key handling
  - `[low]` `[reject]` a hanging scan cannot be restarted — given up after 35 s by default, documented, and the window can be closed
  - `[false]` `[reject]` a recording failure looks like a connection failure — the heading refers to the messages, which name the folder; "New run" is right once that is repaired
  - `[false]` `[reject]` the "needs a person" test does not isolate stdin — `_at_a_terminal` is tested for stdin and stdout apart in `test_belt_test.py`
  - `[false]` `[reject]` no finished, unconfirmed real run is tested — `_run_is_over` does not distinguish real from simulated, and is tested with an unconfirmed stop
  - `[false]` `[reject]` the confirmation never expires — the story says once for each opening of the window
  - `[false]` `[reject]` the plan file contradicts its status — about the plan file only; filled in at finalize
  - *Edge Case Hunter*
  - `[medium]` `[patch]` a long device name — same as Blind Hunter's
  - `[low]` `[reject]` Bluetooth turned off between scan and connection shows bleak's raw text — it does contain "Bluetooth device is turned off"; a better text needs the error itself, which `session.py` turns into text
  - `[low]` `[reject]` after an error in the window, later failed connections lack the advice — needs a fault in the window first; the reason is still shown
  - `[low]` `[reject]` senseless `--timeout` values — same as Blind Hunter's
  - `[low]` `[patch]` a name of spaces is shown as blank — now "(no name)"
  - `[low]` `[patch]` the help of `window` says simulated only — now names `--real`
  - *Verification Gap*
  - `[medium]` `[patch]` the scan's own time in its limit is untested — test added, fails without it
  - `[medium]` `[patch]` plug warnings are never laid out in the real window — test added, fails with a lower warning area
  - `[medium]` `[patch]` a long name on the confirmation page is untested — test added, fails without the shortening
  - `[low]` `[patch]` leaving while connecting could print advice about buttons that are gone — asserted, fails without the condition
  - `[medium]` `[patch]` the unshortened name in `_go_on` — same as Blind Hunter's
  - *Intent Alignment*
  - `[medium]` `[patch]` nothing tests that the scan puts likely treadmills first — test of `devices.scan` added
  - `[false]` `[reject]` "off" and "not allowed" are not shown in a window test — the window shows `scan.problem` as it is, which is tested; the sentences are tested apart
  - `[false]` `[reject]` the permission question is a stand-in — real Bluetooth is forbidden in the build; noted on 3.5
  - `[false]` `[reject]` a second run on one `BleakLink` is not exercised — each `connect` makes a new client, and nothing of the old event loop is kept; noted on 3.5
  - `[maybe-false]` `[reject]` a cancelled connection attempt may leave something behind in macOS — would settle it: closing while connecting, with real Bluetooth (3.5); low if wrong, because the process ends
  - `[false]` `[reject]` readability is checked without a screen — as the epic asks; noted on 3.5
  - `[false]` `[reject]` the refusal is tested with subprocesses — that is the surface the story names
  - `[false]` `[reject]` a device that is not likely can be picked — the story lists all devices and only marks the likely ones
  - `[false]` `[reject]` no second run after an unconfirmed stop — the rule of 3.1
  - `[false]` `[reject]` the same device picked again needs the text again — "a newly picked device is confirmed anew"
  - `[false]` `[reject]` terminal wording in the conditions — the story asks for the same ones; the keys work in the window too
  - `[false]` `[reject]` Space types in the confirmation field — the text has spaces, and there is no run then; documented
  - `[false]` `[reject]` a failed connection makes the exit code 1 — as for `run`; documented
  - `[false]` `[reject]` `--timeout`, the first scan by itself and the cleaned names are additions — each serves the scan the story asks for, and none connects

## Design Notes

**Passing in.** A frozen dataclass in `panel.py` holds what the real treadmill needs: `scan()` (async, returns the devices), `link_to(address)`, `is_likely(device)`, the advice about other apps, conditions, details and confirmation text. `Panel` gets either a link or this; without it, choosing and confirming are refused.

**One thread.** `_work` waits for one of: leave, scan, run. A scan is an `asyncio.run` under a total time limit, cancelled by `leave`. Opening with `--real` asks for the first scan.

**Choosing** is a state in `View`, decided in `Panel` under its lock: true from the opening or "Another treadmill" until `connect(device, typed)` succeeds. `connect` compares exactly (no strip), takes only a device of the latest finished scan, makes the link, ends the choosing and asks for a run, in one step. While choosing, `new_run` is refused. "Another treadmill" is possible when `can_go_again` is.

**Keys.** The event filter lets a key through to the text field only if `Panel` says choosing AND the field has the focus. Everywhere else Space and the letters work as today. Ask the panel for this at each key, not the last drawn page, so that a late redraw cannot swallow a Stop. When the run begins, the field is cleared and loses the focus.

**List.** A Qt list makes its first row "current" when it gets the focus. Use the selected rows, never the current one. Names come from strangers' devices: show them as plain text.

**Layout.** The stage takes the place of readings, warning and Start row (a stack, added only with `--real`, so the simulated window keeps its size). Stop keeps its place. Two steps: list, then conditions and text field, with a way back.

**Failure.** The heading of a run that never connected gives the reason and `CHECK_BEFORE_RECONNECT`; without a reason it points to the messages.

## Verification

**Commands:** (independent, run side by side)
- `uv run pytest -q tests/test_panel.py tests/test_devices.py` -- expected: all pass
- `uv run pytest -q tests/test_window.py` -- expected: all pass
- `uv run pytest -q tests/test_cli.py tests/test_terminal.py tests/test_ble.py tests/test_fitshow_status.py` -- expected: all pass, unchanged
- `uv run pytest -q tests/test_belt_test.py` -- expected: all pass, unchanged
- `git diff --stat <baseline> -- src/treadmill/control.py src/treadmill/run.py src/treadmill/session.py src/treadmill/ble.py` -- expected: empty

**Manual checks:**
- Render each stage offscreen, with stand-ins, to an image at the smallest size, and look at it.

## Auto Run Result

Status: built

**Summary:** `treadmill window --real` scans, lets the owner pick a treadmill, shows the safety conditions of `run --real`, and connects only after the exact confirmation text. Without `--real` the window stays simulated. All 7 requirements are built. No real Bluetooth was used.

**Files changed:**
- `src/treadmill/panel.py` -- the stage before a run: scan, results, the check of the confirmation, another treadmill
- `src/treadmill/window.py` -- list and confirmation, REAL notice and title, why a connection failed
- `src/treadmill/devices.py` -- a plain sentence for each scan error
- `src/treadmill/cli.py` -- `window --real` and `--timeout`, with the refusals
- `tests/test_panel.py`, `tests/test_window.py`, `tests/test_devices.py` -- tests for all of it; one wall-clock test of 3.1 repaired
- `README.md` -- the window on the real treadmill
- `story-the-owner-does-a-full-workout-from-the-window-on-the-real-tr.md` -- a note for 3.5

**Review** (thorough, as pinned): 40 findings. Patched, by root cause: 0 high, 4 medium, 3 low. Deferred: none. Rejected: 30, each with its reason in `## Review Triage Log`.

**Follow-up review recommended: false.** Four medium entries were patched, but no specific unverified risk is left by them: three only add tests, the fourth shortens a name, and deliberate faults in a copy showed that the new tests notice.

**Verification:** on the final code 1018 tests passed, run in parts: window and cli 142, panel, devices, terminal, ble, status and belt test 405, the rest 471. Seven deliberate faults, among them a loosened confirmation and a device from an old scan, were each caught. The four protected files have no difference from the baseline. List, confirmation and connected stages were rendered without a screen at the smallest size and looked right.

**Residual risks:**
- Real scanning, the macOS permission question, connecting and the look on the real display are untried until 3.5.
- If Bluetooth is turned off between the scan and the connection, the reason shown is bleak's raw text.
