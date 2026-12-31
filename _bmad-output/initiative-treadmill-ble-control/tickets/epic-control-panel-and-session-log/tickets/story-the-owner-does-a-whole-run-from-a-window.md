---
id: 1
type: story
title: "The owner does a whole run from a window"
parent: epic-control-panel-and-session-log
covers: [R1, R2]
after: ["2.3"]
refined: true
hitl: false
risk: high
---

# The owner does a whole run from a window

## Description

The first window: the controls and live readings of a run, on the simulated treadmill. It uses the same control as the terminal run (2.3), and proves the risky part first: Stop stays immediate with a window in the way.

## Requirements

1. **A whole run works from the window** (R1)
   **Given** the window opened with one command, on the simulated treadmill
   **When** the owner presses Start, Faster, Slower and Stop
   **Then** each does what the same key does in the terminal run, with the same steps of 0.2 km/h and the same limits
   **And** the window says clearly that the treadmill is simulated and nothing will move

2. **Live readings show** (R1)
   **Given** a run in progress
   **When** treadmill data arrives
   **Then** the window shows the named state, the set speed, the elapsed time and any speed that is waiting, within 1 second
   **And** the speed is labelled as the one the treadmill is set to, and a value not known yet is shown as unknown, not as 0
   **And** no distance is shown; that comes with 3.3

3. **Every message reaches the owner** (R1)
   **Given** any message or warning that the terminal run would print
   **When** it comes up
   **Then** the window shows it, and earlier ones can be scrolled back to
   **And** a warning to pull the power plug stands out and stays in view until the run has ended or the owner has confirmed that the belt stands still

4. **Stop cannot be missed** (R2)
   **Given** the window in any state, at its smallest size too
   **When** the owner looks for Stop
   **Then** it is the largest button, unlike the others in colour and text, fully visible and enabled
   **And** pressing it when there is no connection sends nothing and says so

5. **Space always means Stop** (R2)
   **Given** the window in front, with any button or part of it selected
   **When** the owner presses Space
   **Then** Stop is asked for, and the selected button is not pressed
   **And** the letters of the terminal run work too, a held key counts as in the terminal, and the keys are shown

6. **Stop is immediate** (R2)
   **Given** any state while connected, with readings and many messages coming in
   **When** the owner presses the Stop button or Space
   **Then** Stop is the next command written, within 500 ms of the press, and nothing waiting is sent afterwards
   **And** the recording holds the time from the press to the write

7. **A busy window does not hold up the treadmill's control** (R2)
   **Given** a run, and a window that does not respond for 3 seconds
   **When** the app itself has a reason to stop the belt, such as a set speed that is too high
   **Then** Stop is written as fast as it is without a window, and the treadmill is asked for its state all the while

8. **Leaving stops the belt** (R2)
   **Given** a run in which start was sent and Stop is not confirmed yet
   **When** the owner closes the window, quits the app, or ends it with Ctrl-C, a kill or a closed terminal
   **Then** Stop is sent as in the terminal run, and the window stays open and says why until the stop is confirmed by the treadmill or by the owner, or the connection is lost
   **And** then it closes by itself, and no part of the app is left running
   **And** closing the window when nothing was started ends the app at once

9. **An error in the window stops the belt** (R2)
   **Given** a run in which start was sent
   **When** an unexpected error happens in the window's own code
   **Then** Stop is sent, the error is shown or printed, and the recording holds it

10. **The owner can confirm that the belt stands still** (R2)
    **Given** a treadmill that stays on "stopping"
    **When** the app offers the confirmation, as in the terminal run
    **Then** a button for it appears, apart from Stop, and the letter works too
    **And** it does the same as in the terminal, and is not there at any other time

11. **The owner goes again after a break** (R1)
    **Given** a run that has ended, with its stop confirmed by the treadmill or the owner
    **When** the owner asks for a new run in the window
    **Then** a new run begins without reopening the window, at the slowest speed, and Start is again a press of its own
    **And** nothing from the earlier run is sent, and a treadmill that is not at rest is not started

12. **Every simulated treadmill can be rehearsed** (R1)
    **Given** the simulated treadmills that the terminal run offers
    **When** the owner opens the window with one of them
    **Then** the run behaves and ends as it does in the terminal

## Boundaries

- Must not connect to the real treadmill during the build or in any test. In this story the window has no way to reach it.
- Must not change: the terminal commands and what they do, the speed cap, the start-speed gate, the retry of speeds, how Stop is repeated and confirmed, and that the Mac stays awake during a run.
- The terminal commands go on working when the window's library is not installed or cannot open a screen.
- Out: picking the real treadmill (3.2), the CSV and distance (3.3), reconnecting (3.4), typing in a speed.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/epic-control-panel-and-session-log.md, Requirements R1 and R2, Constraints C1 to C4
- story — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/story-the-owner-controls-a-whole-run-from-the-terminal.md, Requirements
- hardware — docs/hardware/fs-9f1b07.md, Second and Third sitting
- prd — docs/prd.md, Story 4.1

## Notes

- Decision: 2026-12-31 — approved for unattended building, at the owner's request.
- Assumption: the window is as plain as possible: readings on top in large type that can be read while walking, the buttons below, Stop largest, messages at the bottom. No design document is planned.
- Assumption: the window is opened with a new command beside `run`, and the app's text stays in English.
- Checked on 2026-12-31 on the owner's Mac (macOS 13.7.8, Intel, Python 3.14): PySide6 6.11.3 installs and opens a window, also without a screen (`QT_QPA_PLATFORM=offscreen`). The small package `PySide6-Essentials` is enough when the treadmill's control runs on a thread of its own. Qt's asyncio bridge needs the full package, which takes about 1.2 GB, and would not meet criterion 7.
- Watch out: macOS slows down apps whose window is hidden or covered (App Nap). `caffeinate` may not prevent that. The owner checks it in 3.5.
- High risk: a late or lost Stop would happen with someone on the belt. Extra check: the owner uses the window beside the belt before anyone walks on it (3.5).
