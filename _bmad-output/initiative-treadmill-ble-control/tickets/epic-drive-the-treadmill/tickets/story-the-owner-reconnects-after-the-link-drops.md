---
id: 4
type: story
title: "The owner reconnects after the link drops"
parent: epic-drive-the-treadmill
covers: [R3, R7, R8]
after: [3]
refined: true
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

5. **A belt that is still moving is handed back to the owner** (R7)
   **Given** a belt that ran on while the connection was lost
   **When** the app has reconnected
   **Then** it says that the belt is moving and at which set speed, and the owner can change the speed or stop it at once
   **And** the app itself sends neither start, nor a speed, nor Stop
   **And** if a Stop was not confirmed before the drop, the app says so and shows the Stop key

6. **Nothing old is sent** (R7)
   **Given** speeds or commands that were waiting or unanswered when the connection dropped
   **When** the app reconnects
   **Then** none of them is sent, and the app never starts the belt by itself

7. **A failed reconnect leaves the owner in charge** (R7)
   **Given** a treadmill that is off, out of range or held by another app
   **When** the owner asks to reconnect
   **Then** the app explains that it could not connect, and the owner can try again or leave
   **And** it does not retry by itself

8. **Drops are recorded** (R8)
   **Given** a run with a drop and a reconnect
   **When** the run ends
   **Then** its recording holds the time of the drop, of each attempt to reconnect and of its result
   **And** an unplanned drop can be told apart from the owner leaving

9. **A closed terminal does not keep the app running for ever** (R3)
   **Given** a run or belt test whose terminal was closed, so that nobody can press a key
   **When** Stop was accepted and the treadmill still reports "stopping" one minute later
   **Then** the app ends, lets go of the Bluetooth connection and lets the Mac sleep again
   **And** it sends nothing more, and the recording says that the stop was not confirmed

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

- Decision: 2026-12-30 — if the belt is still moving after a reconnect, the app gives control back to the owner and does not stop it (owner).
- Decision: 2026-12-31 — after the terminal was closed and the treadmill stays on "stopping", the app ends by itself after a minute and sends nothing more (owner). This settles DW-9.
- Decision: 2026-12-31 — this also holds when the owner's Stop was not confirmed before the drop (owner): the app says so, and the owner presses Stop again.
- From 2.2: on 2026-12-30 the belt still ran 60 seconds after Bluetooth went off, and the treadmill accepted a new connection.
- Decision: 2026-12-31 — "at once" in R7 means within 1 second of macOS reporting the drop, and 5 seconds without data counts as silent.
- From 2.3: a run sends speeds only after its own start, because the write point needs one. After a reconnect to a belt that still runs, the speed keys are therefore refused and only Stop is sent; This ticket changes that: after a reconnect to a moving belt the speed keys work again without a new start (requirement 5). A drop is recorded as 'disconnect'.
