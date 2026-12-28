---
id: 5
type: story
title: "The owner rehearses speed changes, pause and resume"
parent: epic-drive-the-treadmill
covers: [R1, R3, R4]
after: [1]
refined: true
hitl: false
risk: high
---

# The owner rehearses speed changes, pause and resume

## Description

Today's belt test sends one speed, right after start, and never pauses. It cannot show whether a speed was ignored or only dropped during a countdown, nor how a pause is signalled. This adds a longer test, chosen with an option and rehearsed here on the simulated treadmill. The real belt test (2.2) then runs it.

## Requirements

1. **The longer test runs from start to stop** (R1)
   **Given** no treadmill and no Bluetooth
   **When** the owner chooses the longer test
   **Then** it takes control, starts, asks for 2.0 km/h at once, holds 15 seconds, asks for 2.0 again, holds, changes to 1.5, holds, pauses, holds, resumes, holds and stops
   **And** it prints each command with the treadmill's answer, and each step as it begins

2. **A dropped speed can be told from an ignored one** (R4)
   **Given** three simulated treadmills: one that applies speeds at once, one that accepts but drops speeds during a start countdown, and one that accepts but never applies them
   **When** the longer test runs on each
   **Then** the three recordings differ in the speed reported after the first and the second request
   **And** the step each command belongs to can be read from the recording

3. **Late answers are not mixed up** (R1)
   **Given** a speed or pause whose write timed out and was tried again, or whose answer is late or never comes
   **When** a later command of the same kind is sent, or Stop is sent because the test ended
   **Then** the late answer is never reported as the later command's answer
   **And** a Stop the treadmill accepted is not reported as unanswered

4. **Stop goes first at every step** (R3)
   **Given** the longer test at any step, including paused and during a countdown
   **When** the owner presses Ctrl-C
   **Then** Stop is the next command written, within 500 ms, and no later step is sent

5. **A failure ends the test** (R1, R3)
   **Given** a simulated treadmill that refuses or never answers a speed, pause or resume
   **When** the test reaches that step
   **Then** the app names the command and the reason, sends Stop and exits with an error
   **And** if Stop cannot be confirmed, it tells the owner to pull the power plug

6. **The real treadmill still needs a person** (R1)
   **Given** the owner chooses the longer test on the real treadmill
   **When** the app is about to connect
   **Then** it shows the safety conditions and the highest speed the test will ask for, says that Stop must already have worked at 1.0 km/h, and waits for the typed confirmation

## Boundaries

- Must not connect to the real treadmill during the build or in any test (epic C4).
- Must not change: the belt test without the new option, the speed cap, and what `scan` and `listen` do.
- Out: live control by the owner, holding a speed until the belt runs, and retrying refused commands (2.3).

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Requirements R1, R3, R4, Constraints C1–C5
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md
- prd — docs/prd.md, Critical behavioral quirk — the "start-speed gate"

## Notes

- Decision: 2026-12-28 — the owner agreed to add this ticket before the real belt test (2.2).
- Assumption: 2.0 and 1.5 km/h, and 15 seconds before the second request, so that a countdown is over by then.
- High risk: the same sequence moves the real belt next. Extra check: the owner reads through one recorded rehearsal of it before 2.2.
- From 2.1: answers carry only the command code, so a write that timed out can leave an entry that takes the answer to a later command with the same code (set speed; pause and stop). Criterion 3 covers it.
