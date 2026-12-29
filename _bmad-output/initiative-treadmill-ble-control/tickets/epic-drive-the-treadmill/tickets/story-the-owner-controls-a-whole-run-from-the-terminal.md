---
id: 3
type: story
title: "The owner controls a whole run from the terminal"
parent: epic-drive-the-treadmill
covers: [R1, R3, R4, R6, R8]
after: [2]
refined: false
hitl: false
risk: high
---

# The owner controls a whole run from the terminal

## Description

The belt test follows a fixed script. Here the owner drives: start, change speed, pause, resume and stop, as often as needed, while live readings show. The simulated treadmill behaves as the belt test (2.2) showed the real one does. Epic 3 puts a window on this same control.

## Requirements

1. **A whole run works from one command** (R1)
   **Given** a run on the simulated treadmill
   **When** the owner starts, raises the speed, lowers it, pauses, resumes and stops, each with a single key and no Enter
   **Then** each action reaches the treadmill in that order, and the app shows whether each was accepted
   **And** the keys are shown on screen, and any other key does nothing
   **And** after each speed change the reported speed comes within 0.1 km/h of the target

2. **Live readings show throughout** (R4)
   **Given** a run in progress
   **When** treadmill data arrives
   **Then** the terminal shows the latest speed, distance, elapsed time and named state
   **And** the owner can still give commands while the readings update

3. **States are named from the real recording** (R4)
   **Given** the recordings of the belt test
   **When** they are replayed
   **Then** idle, running, paused and stopped, and the countdown if there is one, are each named at the moment the hardware record gives

4. **An early speed waits for the belt** (R6)
   **Given** the belt is not running yet
   **When** the owner asks for one speed and then another
   **Then** neither is sent until the treadmill reports running, and then only the latest is sent, once
   **And** a stop or pause before that cancels it, and the owner is told

5. **Stop overtakes everything** (R3)
   **Given** any state while connected, including a waiting speed, an unanswered command or a pause
   **When** the owner stops
   **Then** Stop is the next command written, within 500 ms, and nothing waiting is sent afterwards

6. **Leaving stops the belt** (R3)
   **Given** a run in which start was sent
   **When** the app ends by Ctrl-C, an error or a closed terminal
   **Then** Stop is sent first, and if it cannot be confirmed the app tells the owner to pull the power plug

7. **Answers are matched to the right command** (R1)
   **Given** a speed change or pause that was never answered or was answered late
   **When** a later command of the same kind, or Stop, is sent
   **Then** the late answer is never reported as the later command's answer
   **And** a Stop the treadmill accepted is not reported as unanswered

8. **A refused or unanswered command is retried** (R1)
   **Given** a speed change, pause or resume that is refused or not answered
   **When** the app retries it
   **Then** it is sent at most 3 times in all, and the owner sees each failure
   **And** a newer speed, a pause or Stop replaces the retry, so an old speed is never sent after it
   **And** if the last try fails, the app says so clearly, the run goes on, and Stop still works

9. **Actions that do not fit the state are harmless** (R1)
   **Given** a belt that is not running
   **When** the owner pauses, or resumes without a pause
   **Then** the app says why nothing happened, sends nothing, and goes on

10. **The Mac stays awake during a run** (R3)
   **Given** a run in progress
   **When** nobody touches the Mac for longer than its sleep setting
   **Then** the Mac does not go to sleep, so Stop can still be sent
   **And** normal sleep is allowed again once the run ends

11. **The run is measured** (R8)
    **Given** any run, finished or cut short
    **When** it ends
    **Then** its recording gives, with timestamps, every command and its answer, every reported speed, the time from each Stop action to its write, and any disconnect
    **And** from the recording alone one can tell, for each speed change, whether the reported speed came within 0.1 km/h of the target within 5 s

## Boundaries

- Must not connect to the real treadmill during the build or in any test (epic C4).
- Must not change: the speed cap, the refusal of bad speeds, the typed confirmation before the real treadmill, and what `scan`, `listen` and `belt-test` do.
- Out: reconnecting (2.4), the window and the CSV log (Epic 3).

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Requirements R1, R3, R4, R6, R8, Constraints C1–C4
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md
- spike — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/spike-does-the-belt-obey-fitshow-commands-and-do-its-signals-match.md, Acceptance Criteria 2–5
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, OKRs, Journeys UJ-1 and UJ-2
- prd — docs/prd.md, Stories 2.4 and 3.2 (incline details no longer apply)

## Notes

- Decision: 2026-12-28 — the owner gives commands with single keys.
- Decision: 2026-12-28 — a command that is refused or not answered during a run is retried.
- Open question: how much does one key press change the speed: 0.1 km/h only, or also a larger step on another key?
- Assumption: at most 3 tries, then a warning while the run goes on (docs/prd.md NFR2).
- Open question: does this treadmill need the start-speed gate? 2.2 settles it. If not, criterion 4 is cut.
- Assumption: Stop ends the run. To go again, the owner starts a new run.
- High risk: a late or lost Stop would happen with someone on the belt. Extra check: after the build, the owner makes one real run, beside the belt, before anyone walks on it.
- From 2.1: a write that timed out can leave an entry that takes the answer to a later command with the same code (set speed; pause and stop). 2.5 settles it; criterion 7 keeps it settled when commands are retried.
- From 2.5: after one lost write, every later command with the same code is answered in doubt, so it waits the full answer time (3 s) and is sent twice, until the run ends. Harmless in the belt test, but it would slow every speed change in a live run.
- Decision: 2026-12-28 — commands go over FitShow (2.6). The two notes above describe FTMS answers; check criteria 7 and 8 against the FitShow answers 2.2 records before this story is approved.
- From 2.6: commands are written once and never matched to an answer, and Controller._unanswered is gone, so the 2.1 note about it no longer applies; a retried start or resume could restart a belt that somebody paused.
