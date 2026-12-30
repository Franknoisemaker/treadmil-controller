---
id: 7
type: story
title: "Stop cannot start the belt again"
parent: epic-drive-the-treadmill
covers: [R3, R4]
after: [6]
refined: true
hitl: false
risk: high
---

# Stop cannot start the belt again

## Description

In the real early Stop run of 2026-12-30, the treadmill reported a new countdown and a new start after Stop had been sent three times in 1.5 seconds. The app repeats Stop by itself, so it could cause this. It also trusts a reported speed that is the requested speed, not the belt's. This fixes both before the belt test (2.2) goes on.

## Requirements

1. **Stop is not repeated while the treadmill is stopping** (R3)
   **Given** a simulated treadmill that accepted Stop and reports that it is stopping
   **When** time passes, or the owner presses Ctrl-C again
   **Then** no further Stop is written while it goes on reporting that, and the owner is told that Stop was accepted
   **And** if it has not ended 5 seconds after Stop, the app tells the owner to pull the power plug

2. **Stop is still repeated when it did not work** (R3)
   **Given** a Stop that could not be written, was not answered, or was followed by a report of running or a countdown
   **When** 1 second has passed, or the owner presses Ctrl-C again
   **Then** Stop is sent again, and the first Stop is still written within 500 ms of the action

3. **The real recording is rehearsed** (R3)
   **Given** a simulated treadmill that, as on 2026-12-30, counts down for 3 seconds, reports the requested speed as its speed, and starts again when Stop is repeated while it is stopping
   **When** the owner presses Ctrl-C four times within 3 seconds
   **Then** the treadmill does not start again, and the run ends with a confirmed Stop

4. **A new start after Stop is caught** (R3)
   **Given** a treadmill that reports a countdown or a start after Stop was accepted, on either channel
   **When** the report arrives
   **Then** the app sends Stop and tells the owner to pull the power plug
   **And** the run ends with an error, even if a later Stop is confirmed

5. **"Stopped" rests on the state, not on the speed** (R3, R4)
   **Given** a treadmill that accepted Stop
   **When** the app decides whether the belt has stopped
   **Then** it says so only after the treadmill has reported ended or idle for 10 seconds, and asks the owner to check the belt
   **And** a reported speed of 0 alone never counts

6. **The reported speed is named for what it is** (R4)
   **Given** any belt test
   **When** the app shows the speed, or the safety conditions before a real run
   **Then** it calls it the speed the treadmill says it is set to
   **And** the conditions say that the app cannot notice a belt that runs too fast, and that the belt runs on if Bluetooth drops

## Boundaries

- Must not connect to the real treadmill during the build or in any test (epic C4).
- Must not change: the speed cap, the check of the speed unit before start, the typed confirmation, and that Stop goes ahead of everything else.
- Out: live control (2.3), reconnecting (2.4).

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Requirements R3 and R4, Constraints C1–C5
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md, States
- hardware — docs/hardware/fs-9f1b07.md, Belt test over FitShow
- capture — docs/hardware/captures/belt-test-2026-12-30-171222-real.jsonl, from 7.7 s on

## Notes

- Decision: 2026-12-30 — the owner approved this ticket.
- Assumption: the repeated Stops caused the reported restart. It is seen in one run only. The fix is safe if the cause is another one, because criterion 4 still catches a restart.
- High risk: sending Stop less often is wrong if the treadmill misses one. Extra check: the next real Stop runs in 2.2 are done with the plug in hand.
- This replaces parts of 2.6: Stop repeated until confirmed, and speed 0 as proof of a standstill.
