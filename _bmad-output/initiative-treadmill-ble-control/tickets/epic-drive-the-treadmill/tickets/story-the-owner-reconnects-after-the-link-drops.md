---
id: 4
type: story
title: "The owner reconnects after the link drops"
parent: epic-drive-the-treadmill
covers: [R7, R8]
after: [3]
refined: false
hitl: false
risk: medium
---

# The owner reconnects after the link drops

## Description

Without a connection the app cannot stop the belt, so a dropped link must never go unnoticed. The app says so at once, forgets anything it had waiting, and lets the owner reconnect from the same session.

## Requirements

1. **A drop is reported at once** (R7)
   **Given** a run on the simulated treadmill, in any state
   **When** the connection drops
   **Then** within 1 second the app says the connection is lost, without waiting for a command to fail
   **And** if start had been sent, it says the app can no longer stop the belt and to pull the power plug if it is moving

2. **A silent link is reported** (R7)
   **Given** a connected treadmill, which reports about once a second
   **When** no treadmill data arrives for 5 seconds
   **Then** the app warns that it no longer hears from the treadmill, and Stop still works

3. **Old readings are not shown as live** (R7)
   **Given** a dropped connection
   **When** the owner looks at the terminal
   **Then** the last speed and state are marked as old

4. **The owner reconnects without restarting** (R7)
   **Given** a dropped connection
   **When** the owner asks to reconnect and the treadmill is reachable
   **Then** the app connects to the same treadmill, can command it again, and shows live readings and the state the treadmill reports
   **And** speed changes and Stop work as before

5. **Nothing old is sent** (R7)
   **Given** speeds or commands that were waiting or unanswered when the connection dropped
   **When** the app reconnects
   **Then** none of them is sent, and the app never starts the belt by itself

6. **A failed reconnect leaves the owner in charge** (R7)
   **Given** a treadmill that is off, out of range or held by another app
   **When** the owner asks to reconnect
   **Then** the app explains that it could not connect, and the owner can try again or leave
   **And** it does not retry by itself

7. **Drops are recorded** (R8)
   **Given** a run with a drop and a reconnect
   **When** the run ends
   **Then** its recording holds the time of the drop, of each attempt to reconnect and of its result
   **And** an unplanned drop can be told apart from the owner leaving

## Boundaries

- Must not connect to the real treadmill during the build or in any test (epic C4).
- Must not change: Stop, the speed cap and the start-speed gate work after a reconnect as they did before it.
- Out: reconnecting automatically (later), and showing the connection in the window (Epic 3).

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Requirements R7 and R8, Constraints C1 and C4
- spike — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/spike-does-the-belt-obey-fitshow-commands-and-do-its-signals-match.md, Acceptance Criterion 6
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, Journeys UJ-3, OKR-3, Risks
- prd — docs/prd.md, Story 3.3

## Notes

- Open question: if the belt is still moving when the app reconnects, does the app stop it or hand control back to the owner? And if the owner's Stop was unconfirmed when the link dropped, is Stop sent again? It matters: on 2026-12-30 the belt still ran 60 seconds after Bluetooth went off, and the treadmill accepted a new connection.
- Assumption: "at once" in R7 means within 1 second of macOS reporting the drop, and 5 seconds without data counts as silent.
