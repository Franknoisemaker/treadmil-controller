---
id: 2
type: story
title: "The owner connects the window to the real treadmill"
parent: epic-control-panel-and-session-log
covers: [R3]
after: [1]
refined: true
hitl: false
risk: high
---

# The owner connects the window to the real treadmill

## Description

The window can now drive the real treadmill. The owner picks it from what the scan finds and confirms the safety conditions, as the terminal asks today. The build proves this without Bluetooth; the owner tries it for real in 3.5.

## Requirements

1. **The real treadmill has to be asked for** (R3)
   **Given** the command that opens the window
   **When** the owner does not ask for the real treadmill in it
   **Then** the window drives the simulated one, and cannot be switched to the real one while open
   **And** the window always shows which of the two it drives

2. **The owner picks the treadmill in the window** (R3)
   **Given** a window opened for the real treadmill
   **When** the scan ends
   **Then** the devices found are listed with name and address, and likely treadmills are marked and come first
   **And** none is chosen for the owner, and the owner can scan again
   **And** the window tells the owner to close other apps that use the treadmill's Bluetooth

3. **Nothing found is explained** (R3)
   **Given** a scan that finds nothing, or Bluetooth that is off or not allowed for this app
   **When** the scan ends
   **Then** the window says what is wrong and what to do, and the owner can scan again

4. **The safety conditions come before the connection** (R3)
   **Given** a chosen treadmill
   **When** the owner goes on
   **Then** the window shows the same safety conditions, treadmill and speed cap as the terminal run does
   **And** the app connects only after the owner has typed the same confirmation text exactly
   **And** without it nothing connects and nothing is sent

5. **Connecting is visible and can be left** (R3)
   **Given** a confirmed treadmill
   **When** the app connects
   **Then** the window shows connecting, and then connected or why it failed
   **And** after a failure the owner can try again or pick another device, and a newly picked device is confirmed anew
   **And** closing the window while it connects ends the app and sends nothing

6. **A second run needs no second confirmation** (R3)
   **Given** a run on the real treadmill that has ended, in a window still open
   **When** the owner begins a new run with the same treadmill
   **Then** the app connects without a new scan or typed text
   **And** the belt still starts only at the press of Start

7. **A person has to be there** (R3)
   **Given** the command for the real treadmill, run by a script or without a terminal
   **When** it starts
   **Then** it refuses, as the terminal run does, and connects to nothing

## Boundaries

- Must not connect to the real treadmill or use real Bluetooth during the build or in any test. Do not open the window for the real treadmill to try it out.
- Must not change: the conditions, the confirmation text and the choice of device in the terminal commands.
- Out: remembering the treadmill or the confirmation between openings, connecting by itself, reconnecting after a drop (3.4).

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/epic-control-panel-and-session-log.md, Requirements R3, Constraints C1 and C2
- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Constraints C4 and C5
- hardware — docs/hardware/fs-9f1b07.md, FTMS control: refused (the advertised name varies)
- prd — docs/prd.md, NFR4

## Notes

- Decision: 2026-12-31 — approved for unattended building, at the owner's request.
- Assumption: the typed confirmation stays, once for each opening of the window. The owner may want something quicker after the first workouts.
- High risk: a mistake here could move the real belt unasked. Extra check: 3.5 begins beside the belt.
