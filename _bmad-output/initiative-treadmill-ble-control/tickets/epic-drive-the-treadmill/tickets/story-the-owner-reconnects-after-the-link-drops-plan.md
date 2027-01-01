---
title: 'The owner reconnects after the link drops'
type: feature
ticket: '4'
created: '2026-12-31'
status: done
baseline_revision: 'a09c5b0de9edcb17e82170c65de56d35e860fc77'
route: 'full'
route_source: 'auto'
risk: 'high'
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
followup_review_recommended: false
context:
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/story-the-owner-reconnects-after-the-link-drops.md'
  - '{project-root}/_bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md'
warnings: ['oversized']
deferred:
  - summary: >-
      An "idle" answer that left the treadmill just before Start can arrive after the first speed report, and the app then stops the run by itself.
    evidence: |-
      `_on_speed` sets `was_active` at the first set speed above 0 after start; a late "idle" on fff1 then counts in `_on_state` as the treadmill having ended the run, and Stop is sent.
      The implementer reproduced it on the baseline commit, so it is older than this change. It fails on the safe side, but ends a run that was fine, and can rarely fail a test.
      This story may not change the existing automatic Stops.
    location: >-
      src/treadmill/control.py, Controller._on_state and _on_speed
    severity: medium
---

<intent-contract>

## Intent

**Problem:** When Bluetooth drops, a run ends and the belt runs on, and a new run may only stop that belt, not change its speed. A link that goes silent without dropping is not reported as such. After the terminal was closed, a treadmill that stays on "stopping" keeps the app alive for ever.

**Approach:** A run survives a drop: it says so at once, forgets what was waiting, marks the readings as old and waits for the owner to reconnect (key `r`) or leave. After a reconnect to a belt that still runs, the owner gets speed keys and Stop back; the app itself sends no command. Silence is reported after 5 s, and with the terminal gone the app lets go after a minute of "stopping". All 9 requirements of the story file apply as written.

## Boundaries & Constraints

**Always:**
- `Controller._write` stays the only caller of `link.write`, with the cap enforced there.
- Each connection gets a new `Controller`; the old one is finished before the next connects. So nothing old can be sent, by construction.
- Only the owner's key begins a reconnect; one press is one attempt.
- Once connected again, Stop works as before the drop: at once, ahead of everything, also while the app still asks for the state.
- Leaving by an error or cancellation while connected still sends Stop if the belt may be moving from this run's start.
- `run.py` stays free of terminal and Bluetooth code (Epic 3 uses it).

**Never:**
- Connect to the real treadmill or use real Bluetooth, in the build or a test (epic C4). Never run anything with `--real`.
- Change how Stop is repeated and confirmed, the cap, the mph conversion, the start conditions, the wait for "running" before a speed, or the existing automatic Stops (among them: no speed report for 3 s).
- Reconnect automatically; let belt tests reconnect (a drop ends them as today); window or CSV (Epic 3).
- Edit ticket files, `tickets.toml`, `deferred-work.md` or `docs/hardware/`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Drop, belt started | any state after start, Stop under way included | within 1 s: connection lost, the app can no longer stop the belt, pull the plug if it moves; how to reconnect or leave; nothing is written | — |
| Drop, never started | connected, at rest | connection lost, without the plug advice; can reconnect | — |
| Waiting or unconfirmed speed | then a drop | told that it is cancelled; never sent later | — |
| Keys while not connected | `s`, `u`, `d`, Space | nothing sent or remembered; the app says why. Space also: cannot stop the belt, pull the plug; the app stays | — |
| Leave while not connected | Ctrl-C, kill, terminal closed | ends, nothing sent, plug advice if start had been sent, exit 1 | during an attempt: the attempt is given up |
| Reconnect, belt runs | `r`; start was sent earlier in this run | "moving", its set speed; `u`/`d` count from that speed, no START needed; Space stops; no command until a key | unit unknown: speeds refused with the reason, Stop works |
| Reconnect, countdown | as above | same, speeds wait for "running" | — |
| Reconnect, at rest | idle or ended | ready; `s` can start again | — |
| Stop unconfirmed before the drop | reconnect | says so, and names Space as the Stop key; sends none itself | reports "stopping": also the existing warning that Stop could restart the belt |
| Reconnect fails | off, out of range, held by another app, hangs, channel missing | says that it could not connect and what to check; `r` again or leave; no retry by itself | drop during the attempt: a failed attempt |
| Second drop | after a reconnect | same as the first | — |
| Silent link | no data on any channel for 5 s | one warning; readings marked old; Stop is still written | data again: says so, readings live |
| Terminal gone, "stopping" | SIGHUP or end of input; Stop accepted; 60 s of "stopping" | ends, disconnects, no further write, recording: stop not confirmed | terminal still there: goes on as today |
| Terminal gone, then a drop | as above | ends as today; waits for nobody | — |

</intent-contract>

## Code Map

- `src/treadmill/control.py` -- `Controller`. `on_drop` -> `_lost` ends the run and writes one Stop to the dead link. `start_attempted` gates speeds (`_check_command`), a second START, `finish`, `_on_state`, `_check_speed_is_reported`, the too-fast check, and reading the range answer. `stop_without_start` lets the owner's Stop through. `confirm_standstill` shows how to end `_stop` and silence all writes (`standstill_confirmed` in `_write`, `_stop_over`, `_stop_action`). `_follow` is the wait while Stop is accepted. `ENDS_THE_APP` is no longer true for a run.
- `src/treadmill/session.py` -- `conduct` (one connection: signals, keep awake, keys, connect, drive, `finish`, report, close, `end` entry), `stop_on_signals` and `_keys` (both bound to one controller), `connect`, `_close`, `_report`. `belt_test.run_test` uses it as well.
- `src/treadmill/run.py` -- `Run`: `_change` (refuses speeds without own start), `_drive`, `_starting`, `_sending`, `Readings`.
- `src/treadmill/terminal.py` -- `_LETTERS`, `status_line`, `Screen` (cuts the line at the window's width), `run`.
- `src/treadmill/ble.py` -- `BleakLink.connect` already makes a new `BleakClient` each time. bleak 3.1: a failed service discovery leaves the peripheral connected, so a failed attempt must be closed; `disconnect()` also calls the disconnect callback; a timeout has an empty message.
- `src/treadmill/simulator.py` -- `SimulatedTreadmill.connect` starts a new `_ticker` every time and `close` cancels it; answers are sent by `call_later`. Defaults serve hundreds of tests: new behaviour is opt-in.
- `src/treadmill/cli.py` -- `SIMULATED`, `_CONDITIONS` ("That also ends the app", "only the plug stops it").
- `tests/test_run.py` (`Stage`, `scenario`: its teardown drops the link and awaits the end), `tests/test_terminal.py` (`App`, in its own process), `tests/test_ble.py` (`FakeClient`), `tests/test_control.py` (`Rig`).

## Tasks & Acceptance

**Execution:**
- [x] `src/treadmill/simulator.py` -- reconnectable: the belt runs on while disconnected, one ticker only, answers from before a drop never reach the next connection; opt-in: drops once some ticks after running, and refuses the next n connects.
- [x] `src/treadmill/control.py` -- silence watch (5 s); letting go after 60 s of "stopping" with nobody there; taking over a belt that runs from this run's earlier start; in a run a drop writes no Stop; advice texts that fit a run.
- [x] `src/treadmill/session.py` -- keys and signals reach the current connection; tell a closed terminal (SIGHUP, end of input) from other stops; a lifecycle that can have several connections for a run and exactly one for a belt test; records and report over all of them.
- [x] `src/treadmill/run.py` -- lost, reconnecting and connected again, with `reconnect` and `leave` as owner's actions; old readings.
- [x] `src/treadmill/terminal.py`, `src/treadmill/cli.py` -- key `r`; status line while not connected and while silent; `--simulate link-drops` (drops about 10 s after running, first reconnect refused); safety text of a real run.
- [x] `tests/` -- every matrix row and criterion; through the pseudo-terminal: drop, failed reconnect, reconnect, speed change, Stop; and a closed terminal on `stays-stopping`, for `run` and `belt-test`. Cover `BleakLink` reconnecting with `FakeClient`. Change tests only where this plan changes behaviour, and weaken none about Stop.
- [x] `README.md` -- losing the connection, `r`, leaving, silence, the closed terminal, `link-drops`, exit codes, recording entries.

**Acceptance Criteria:**
- Given a run whose link dropped while the belt ran, when the owner reconnects and presses nothing, then the writes of the new connection are questions only, for as long as the treadmill reports normally.
- Given a drop at any moment of a run (countdown, running, a speed being tried, Stop sent, the 10 s watch), when the owner reconnects, then no command from before the drop is written.
- Given a run with a drop, a failed and a successful reconnect, when its recording is read, then it holds a timed `disconnect`, a timed entry for each attempt and one for each result (with the reason of a failure); and a run that the owner ended holds no `disconnect`.
- Given a reconnected run on a moving belt, when Space or Ctrl-C is pressed, then Stop is written within 500 ms and confirmed as before, and no speed above the cap can be written.
- Given the default settings, then silence counts from 5 s and letting go from 60 s.

## Implementation Notes

- `session.conduct` now talks to a driver: `Run` itself for a run with any number of connections, `OneConnection` for a belt test.
- Not in the plan: with some caps, such as 4.0 km/h, `d` at the cap was refused as "Not slower", because the next 0.2 km/h fell on the same mph step. It now goes on to the next step that differs. A test of reconnecting above the cap exposed it.
- `test_a_drop_ends_the_run` was replaced, because a drop no longer ends a run.
- By this change the ledger entry DW-9 (closed terminal) looks settled; the ledger itself was not edited.

## Plan Change Log

## Review Triage Log

### 2026-12-31 — Review pass
- verdicts: 5 findings — high 0, medium 0, low 5, false 0, maybe-false 0
- findings:
  - `[low]` `[patch]` README: "has by then already sent Stop itself" is untrue after a reconnect until the belt was taken over — confirmed, `_check_speed_is_reported` needs `start_attempted`; the README now names the exception and says to press Space.
  - `[low]` `[reject]` Before the belt is taken over, an error sends Stop although the last report, over 3 s old, was "stopping" — confirmed, but it is the rule of 2.7 (`_accepted`: a state that is no longer reported does not count as stopped), and it takes an internal error on a silent link; another rule here would need a further guard.
  - `[low]` `[patch]` Wrong reason for refusing a speed when the treadmill is at rest but its last set speed is above 0 — confirmed; it now says that no running belt was reported yet; test added.
  - `[low]` `[patch]` "Could not reconnect: could not connect: ..." — confirmed; said once now, in the recording too; assertions added.
  - `[low]` `[patch]` Docstrings in `session.py` promise Stop on every way out — confirmed; the exception for a dropped run is stated.

## Design Notes

- **Not connected:** Space does not leave, because a person who wants the belt to stop must not lose the app; Ctrl-C and the other signals leave. Space during an attempt is not remembered either: say to press it again once connected.
- **Taking over:** whenever, after a reconnect, the treadmill reports countdown or running *and* a set speed, and this run sent start on an earlier connection; not only at the first look, because the state can come late. From then on the connection counts as started, so the existing guards and the Stop at the end apply as before the drop. The too-fast reference begins at the reported set speed (at least 1.6), else the app would stop a faster belt by itself. A belt this run never started stays Stop-only, as today.
- **Before it is taken over** (state unknown), an error still sends Stop, but not when the treadmill reports rest or "stopping": a repeated Stop could restart it. A failed attempt sends nothing at all.
- **Exit code:** 0 after a drop is possible, when the owner's last Stop was confirmed. 1 when left while not connected, or when an earlier Stop was unconfirmed at a drop or had trouble.
- **`end` entry:** readings and state of the last connection that worked, not of a failed attempt.
- **Attempt:** limit it as a whole (30 s), close the link after a failure, and finish the attempt's controller first so that closing is not recorded as a drop. Say what to check: switched on, in range, no other app connected.
- **Silence:** counts any notification, from the moment the channels are subscribed until the connection ends, after Stop too. On a started belt the existing 3 s guard has then already sent Stop; both stay.
- **Letting go:** 60 s without a break of accepted "stopping", counted from the later of acceptance and the terminal's closing. Same silencing as the standstill key, but `stop_confirmed_by` stays empty. A rest reported meanwhile is followed as today.
- **Status line:** while not connected, `NOT CONNECTED`, `r` and how to leave come first, so 80 columns show them; then the last readings, marked as old.

## Verification

**Commands** (run the three parts at the same time):
- `uv run pytest -q tests/test_control.py` -- expected: all pass
- `uv run pytest -q tests/test_belt_test.py` -- expected: all pass
- `uv run pytest -q --ignore=tests/test_control.py --ignore=tests/test_belt_test.py` -- expected: all pass
- `for i in $(seq 10); do uv run pytest -q tests/test_run.py tests/test_terminal.py || break; done` -- expected: 10 passes

**Manual checks:**
- Drive `uv run treadmill run --simulate link-drops` (simulated, default times) through an 80-column pseudo-terminal: start, wait for the drop, `r` (fails), `r` (works), `u`, Space. Read the screen output and the recording.

## Auto Run Result

Status: built

**Summary:** A run now survives a dropped connection. The app says at once that it is lost and that the belt can no longer be stopped, forgets what was waiting, marks the readings as old and waits for `r` (one attempt each) or Ctrl-C. After a reconnect to a belt that still runs, the speed keys and Stop work without a new start, and the app sends no command by itself. Five seconds without data are reported. With the terminal closed, the app lets go after a minute of "stopping".

**Files changed:**
- `src/treadmill/control.py` — silence watch, letting go, taking over a running belt, no writes after a drop in a run.
- `src/treadmill/session.py` — one lifecycle over several connections; a closed terminal is told apart from other stops.
- `src/treadmill/run.py` — lost, reconnecting and connected again; `reconnect` and `leave`.
- `src/treadmill/terminal.py`, `src/treadmill/cli.py` — key `r`, status line for old readings, `--simulate link-drops`, safety text.
- `src/treadmill/simulator.py`, `src/treadmill/ble.py`, `src/treadmill/belt_test.py` — a belt that runs on while disconnected; a new Bluetooth client for each attempt; the shared lifecycle.
- `README.md`, `tests/` — the new behaviour, and tests for every matrix row.

**Review:** 5 findings from one reviewer. Patched: 4 (high 0, medium 0, low 4). Rejected: 1 low, an old "stopping" report not holding back the Stop after an internal error, because that is the rule of 2.7. Deferred: 1 item, found during implementation and older than this change.

**Follow-up review:** not recommended; nothing above low was patched.

**Verification** (after the patches):
- `tests/test_control.py` 208 passed, `tests/test_belt_test.py` 184 passed, the rest 421 passed.
- `tests/test_run.py` and `tests/test_terminal.py`: 10 of 10 rounds passed, in three parallel streams.
- `link-drops` at default times in an 80-column pseudo-terminal: drop, failed `r`, working `r`, `u`, Space; exit 0, Stop confirmed, recording complete.

**Residual risks:**
- Reconnecting over real Bluetooth was tested only with a stand-in client, as constraint C4 demands. The owner's first real reconnect should be made beside the belt.
- When the link drops after Ctrl-C asked for Stop but before it was confirmed, the run waits for `r` or another Ctrl-C.
- The deferred race can rarely end a good run right after start, with Stop sent.
