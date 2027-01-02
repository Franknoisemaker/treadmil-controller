---
id: 9
type: story
title: "The screen stays on and a good run is not stopped"
parent: epic-drive-the-treadmill
covers: [R1, R3]
after: [4]
refined: true
hitl: false
risk: high
---

# The screen stays on and a good run is not stopped

## Description

During a long run nobody touches the Mac, so its screen saver starts, the screen goes dark and the Mac locks. The first press of Stop may then only wake the screen. The app must keep the screen on for as long as Stop may be needed. It must also stop ending good runs because of a report that the treadmill sent before Start.

## Requirements

1. **The screen stays on during a run** (R3)
   **Given** a run or belt test, in the terminal or the window, simulated or real
   **When** nobody touches the Mac for longer than its screen saver, screen and sleep settings
   **Then** the screen saver does not start, the screen stays on, and the Mac neither locks by itself nor goes to sleep
   **And** this holds from connecting until the run has ended, also while the connection is lost or Stop is not yet confirmed

2. **Normal behaviour returns afterwards** (R3)
   **Given** a run or belt test that has ended in any way, also by a crash or a kill
   **When** the app has let go of the treadmill
   **Then** the screen and the Mac may go to sleep again as the owner has set them

3. **A screen that cannot be kept on is reported** (R3)
   **Given** a Mac on which the app cannot keep the screen on
   **When** the run begins
   **Then** the app warns that the screen may go dark and that the first press of Stop may then be lost
   **And** the run goes on, and nothing about this delays Stop

4. **A late report does not end a good run** (R1)
   **Given** a start that was sent, and an "idle" or "ended" report that the treadmill sent before it
   **When** that report arrives after the first set speed above 0
   **Then** the app does not send Stop, and the run goes on

5. **A real end is still noticed** (R3)
   **Given** a run in which the treadmill has reported a countdown or running
   **When** it then reports idle or ended without a command from the app
   **Then** the app sends Stop at once, as it does now
   **And** if it never reported either, but still reports idle or ended 2 seconds after the first set speed above 0, the app sends Stop as well

## Boundaries

- Must not connect to the real treadmill during the build or in any test (epic C4).
- Must not change: how Stop is sent, repeated and confirmed, the speed cap, the start-speed gate, taking over a moving belt after a reconnect, and the other reasons for which the app stops a run by itself.
- Must not change the Mac's own settings.
- Out: a lid that is closed, a Mac that the owner locks, and a window hidden behind another app.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Requirements R1 and R3, Constraint C4
- story — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/story-the-owner-controls-a-whole-run-from-the-terminal.md, Requirement 10
- deferred work — _bmad-output/initiative-treadmill-ble-control/deferred-work.md, DW-10

## Notes

- Finding: 2027-01-01 — the app runs `caffeinate -i`, which prevents sleep only. On the owner's Mac the screen saver starts after 5 minutes, the screen goes off after 10 (2 on battery), and the password is asked for 5 minutes later. `caffeinate -d` keeps the screen on.
- Finding: 2027-01-01 — a simulated run was frozen for two hours: it was started by a script while the Mac was already falling asleep. Someone who has just pressed a key cannot start a run that way, so this needs no change.
- Finding: the late report of requirement 4 was reproduced on a simulated treadmill only (DW-10). In the real recordings of 2026-12-30, "idle" arrived on another channel up to 0.12 s after Start, so a late one is possible.
- Decision: 2027-01-01 — 2 seconds in requirement 5 (owner). The treadmill reports about once a second, so that is two reports.
- After the build the owner leaves a simulated run untouched for 11 minutes, on mains power, and sees whether the screen stays on.
