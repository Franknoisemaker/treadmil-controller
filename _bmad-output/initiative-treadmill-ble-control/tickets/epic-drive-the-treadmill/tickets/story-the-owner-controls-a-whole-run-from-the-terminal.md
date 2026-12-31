---
id: 3
type: story
title: "The owner controls a whole run from the terminal"
parent: epic-drive-the-treadmill
covers: [R1, R3, R4, R6, R8]
after: [2]
refined: true
hitl: false
risk: high
---

# The owner controls a whole run from the terminal

## Description

The belt test follows a fixed script. Here the owner drives: start, change speed and stop, with single keys, while live readings show. The simulated treadmill behaves as the real one did in the belt test (2.2). Epic 3 puts a window on this same control.

## Requirements

1. **A whole run works from one command** (R1)
   **Given** a run on the simulated treadmill
   **When** the owner starts, raises the speed, lowers it and stops, each with a single key and no Enter
   **Then** each action reaches the treadmill in that order, and the app shows whether the treadmill took it over
   **And** each press of a speed key changes the speed by 0.2 km/h, never above the cap or below 1.6 km/h
   **And** the keys are shown on screen, and any other key does nothing

2. **Live readings show throughout** (R4)
   **Given** a run in progress
   **When** treadmill data arrives
   **Then** the terminal shows the latest set speed, elapsed time, distance and named state, and calls the speed the one the treadmill is set to
   **And** the owner can still give commands while the readings update

3. **States are named from the real recordings** (R4)
   **Given** the recordings of 2026-12-30 and 2026-12-31
   **When** they are replayed
   **Then** idle, countdown, running, stopping and ended are each named at the moment the hardware record gives

4. **An early speed waits for the belt** (R6)
   **Given** a simulated treadmill that, like the real one, accepts a speed during its 3 s countdown and then drops it
   **When** the owner asks for one speed and then another during the countdown
   **Then** neither is sent until the treadmill reports running, and then only the latest is sent
   **And** a Stop before that cancels it, and the owner is told
   **And** the short belt test also waits for running before it sends its speed, so a test at 3.2 km/h runs at 3.2

5. **Stop overtakes everything** (R3)
   **Given** any state while connected, including the countdown and a waiting or retried speed
   **When** the owner presses the Stop key or Ctrl-C
   **Then** Stop is the next command written, within 500 ms of the key press, and nothing waiting is sent afterwards
   **And** this holds when nothing else is happening in the app, whichever part of it receives the Ctrl-C

6. **Leaving stops the belt** (R3)
   **Given** a run in which start was sent
   **When** the app ends by Ctrl-C, an error or a closed terminal
   **Then** Stop is sent first, and if it cannot be confirmed the app tells the owner to pull the power plug

7. **A speed that does not take is retried** (R1)
   **Given** a running belt and a speed that could not be written, or that the treadmill does not report as its set speed within 2 seconds
   **When** the app retries it
   **Then** it is sent at most 3 times in all, and the owner sees each failure
   **And** a newer speed or Stop replaces the retry, so an old speed is never sent after it
   **And** if the last try fails, the app says so clearly, the run goes on, and Stop still works

8. **Start is only sent to a belt at rest** (R1, R3)
   **Given** a treadmill that reports a countdown, running or stopping, or no state
   **When** the owner presses the start key, or a start was not answered
   **Then** no start is sent, and the app says why

9. **There is no pause** (R1)
   **Given** the app and its longer belt test
   **When** the owner looks for pause or resume
   **Then** neither exists, and no pause command can be written
   **And** the longer test goes from its last speed to Stop

10. **The Mac stays awake during a run** (R3)
    **Given** a run in progress
    **When** nobody touches the Mac for longer than its sleep setting
    **Then** the Mac does not go to sleep, so Stop can still be sent
    **And** normal sleep is allowed again once the run ends

11. **The run is measured** (R8)
    **Given** any run, finished or cut short
    **When** it ends
    **Then** its recording gives, with timestamps, every command and its answer, every reported set speed and state, the time from each Stop action to its write, and any disconnect
    **And** from the recording alone one can tell, for each speed change, whether the treadmill reported that speed as set within 5 s and kept it

12. **A treadmill that stays on "stopping" does not trap the owner** (R3)
    **Given** a simulated treadmill that accepts Stop and then, as on 2026-12-31, reports stopping without end
    **When** 5 seconds have passed
    **Then** the app says that the treadmill has not confirmed the stop, and to pull the power plug if the belt moves
    **And** the owner can press a key, shown on screen, to say that the belt stands still; the app then ends without sending anything more
    **And** the recording says that the owner confirmed the stop, not the treadmill
    **And** the same holds for the belt tests

## Boundaries

- Must not connect to the real treadmill during the build or in any test (epic C4).
- Must not change: the speed cap, the conversion to miles per hour and the check of the range answer before start (2.8), the refusal of bad speeds, how Stop is repeated and confirmed (2.7), the typed confirmation before the real treadmill, and what `scan` and `listen` do.
- Out: pause and resume, reconnecting (2.4), the window and the CSV log (Epic 3).

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Requirements R1, R3, R4, R6, R8, Constraints C1–C4
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md
- hardware — docs/hardware/fs-9f1b07.md, Belt test over FitShow, Second and Third sitting
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, OKRs, Journeys UJ-1 and UJ-2
- prd — docs/prd.md, Stories 2.4 and 3.2 (incline and pause no longer apply)

## Notes

- Decision: 2026-12-31 — the owner approved this ticket.
- Decision: 2026-12-28 — the owner gives commands with single keys.
- Decision: 2026-12-28 — a command that is refused or not answered during a run is retried.
- Decision: 2026-12-30 — no pause and no resume (owner). The treadmill ignores the pause command.
- Decision: 2026-12-30 — the start-speed gate stays: the treadmill drops a speed sent during its countdown (2.2).
- Decision: 2026-12-30 — each key press changes the speed by 0.2 km/h (owner).
- Decision: 2026-12-30 — at most 3 tries, then a warning while the run goes on (owner).
- Decision: 2026-12-31 — Stop ends the run. To go again, the owner starts a new run.
- Decision: 2026-12-31 — when the treadmill stays on "stopping", the owner confirms with a key that the belt is still; the app does not send Stop again, because that may start the belt (criterion 12).
- High risk: a late or lost Stop would happen with someone on the belt. Extra check: after the build, the owner makes one real run beside the belt, before anyone walks on it. It includes 10 tape passes at 3.2 km/h (28 to 30 s) and Stop during the countdown, both moved here from 2.2.
- From 2.7: in a test, Ctrl-C was sometimes noticed only when something else woke the app (`test_ctrl_c_while_connecting_sends_nothing` fails now and then). Sent from outside, Stop went out within 50 ms in 32 of 32 rehearsals. Criterion 5 settles it.
