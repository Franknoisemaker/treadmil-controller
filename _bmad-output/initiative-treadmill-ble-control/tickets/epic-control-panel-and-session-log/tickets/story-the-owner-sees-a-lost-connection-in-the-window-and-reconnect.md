---
id: 4
type: story
title: "The owner sees a lost connection in the window and reconnects"
parent: epic-control-panel-and-session-log
covers: [R4, R5]
after: ["2.4", 3]
refined: true
hitl: false
risk: high
---

# The owner sees a lost connection in the window and reconnects

## Description

The belt runs on when Bluetooth drops, and only the plug stops it then. The window must make that impossible to overlook. The reconnecting itself is built in 2.4; here it gets its place in the window and in the CSV.

## Requirements

1. **The connection is always shown** (R4)
   **Given** the window in any state
   **When** the owner looks at it
   **Then** it shows whether the app is not connected, connecting, connected, or has lost the connection

2. **A lost connection stands out** (R4)
   **Given** a run in which start was sent
   **When** the connection drops
   **Then** within 1 second the window says, in a way that cannot be mistaken for normal running, that the app can no longer stop the belt and to pull the power plug if it moves
   **And** the last readings are marked as old, and Start, Faster and Slower are disabled
   **And** Stop stays enabled; pressing it says that it cannot be sent, and it is not kept for later

3. **A silent treadmill is shown** (R4)
   **Given** a connected treadmill
   **When** it sends nothing for the time set in 2.4
   **Then** the window shows that warning, marks the readings as old, and Stop still works

4. **The owner reconnects with a button** (R4)
   **Given** a lost connection
   **When** the owner presses Reconnect and the treadmill can be reached
   **Then** the window shows live readings and the reported state again, without a new scan or typed text
   **And** the app has sent neither a start, nor a speed, nor Stop by itself

5. **A moving belt is handed back** (R4)
   **Given** a belt that ran on while the connection was lost
   **When** the app has reconnected
   **Then** the window says that the belt is moving and at which set speed, and Faster, Slower and Stop work at once
   **And** if an earlier Stop was not confirmed, it says so

6. **A failed reconnect leaves the owner in charge** (R4)
   **Given** a treadmill that cannot be reached
   **When** the owner presses Reconnect
   **Then** the window says why it failed, keeps the advice about the plug, and the owner can try again or close the window
   **And** the app does not try again by itself, and the window responds while it is trying

7. **The CSV holds the drop** (R5; OKR-3)
   **Given** a workout with a drop and a reconnect
   **When** the owner reads its CSV
   **Then** it is one file with the time of the drop, of each attempt and its result
   **And** an unplanned drop can be told from the owner leaving
   **And** the time without a connection adds nothing to the estimated distance, and the CSV says that the distance has a gap

## Boundaries

- Must not connect to the real treadmill during the build or in any test.
- Must not change: how a drop is noticed and what a reconnect may send (2.4), and everything 3.1 says about Stop and leaving.
- Out: reconnecting automatically.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/epic-control-panel-and-session-log.md, Requirements R4 and R5
- story — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/story-the-owner-reconnects-after-the-link-drops.md, Requirements
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, Journeys UJ-3, OKR-3
- hardware — docs/hardware/fs-9f1b07.md, Belt test over FitShow (the belt runs on when Bluetooth drops)

## Notes

- Decision: 2026-12-31 — approved for unattended building, at the owner's request.
- It cannot start before 2.4 is approved and built. If 2.4 changes, read this ticket again first.
- High risk: a drop that goes unnoticed leaves someone on a belt that the app cannot stop. Extra check: the owner turns Bluetooth off during a run beside the belt (3.5).
