---
id: 5
type: story
title: "The owner does a full workout from the window on the real treadmill"
parent: epic-control-panel-and-session-log
covers: [R7]
after: [6, "2.9"]
refined: false
hitl: true
risk: high
---

# The owner does a full workout from the window on the real treadmill

## Description

Only the owner can do this one, at the treadmill: first beside the belt with the plug within reach, then a whole workout on it. It closes the epic, and gives the numbers to correct the estimated distance.

## Requirements

1. **The window works beside the belt** (R7)
   **Given** the owner beside the belt, with the plug within reach
   **When** the owner starts, changes speed and stops from the window
   **Then** the belt does each, and Stop works by button and by Space

2. **The risky moments work on the real belt** (R7)
   **Given** the owner still beside the belt
   **When** the owner stops during the countdown, covers the window with another one for 2 minutes of running, closes the window during a run, and turns Bluetooth off during a run and reconnects
   **Then** the hardware record says what the belt and the window did each time

3. **The distance is corrected** (R7)
   **Given** tape passes counted at two speeds and the length of the belt loop
   **When** the measured distance is compared with the estimate
   **Then** the correction factor is set in the config, or noted as not needed

4. **A full workout runs from the window** (R7)
   **Given** the checks above have passed, and a physical stop that the owner can reach from the belt has stopped the moving belt
   **When** the owner walks a workout of at least 20 minutes with several changes of speed
   **Then** it needs no terminal after the window is open
   **And** its CSV gives the three goals

## Boundaries

- Nobody walks on the belt before criteria 1 and 2 have passed.
- Out: the five workouts that OKR-3 needs; those close the initiative.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/epic-control-panel-and-session-log.md, Requirements R7, Done when
- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Constraints C5, Notes (the physical stop)
- hardware — docs/hardware/fs-9f1b07.md, Third sitting

## Notes

- Open question: which physical stop can the owner reach from the belt? The plug is out of reach (owner, 2026-12-31; see Epic 2's Notes). It is settled and tried before criterion 4.
- The first real run of 2.3 from the terminal comes before this. What it already settled, such as the tape at 3.2 km/h and Stop during the countdown, need not be repeated.
- High risk: someone is on the belt. Extra check: criteria 1 and 2.
- From 3.1, never tried on the real display: that Start works and since_stop_ms is plausible with real mouse and key event times, that Cmd-Q sends Stop first, and App Nap with the window hidden or covered.
- From 3.2, never tried with real Bluetooth: the scan and the macOS permission question from the window, picking and connecting (also a second run on the same treadmill), closing the window while it connects, and typing the confirmation (Space must type there, and be Stop right after).
- From 3.3: no CSV was opened in Numbers or Excel yet; open the first real one in both. The factor to set is the measured distance divided by the estimated one ([distance] factor in config.toml).
- From 3.4, never tried with real Bluetooth: how soon after Bluetooth goes off the window shows CONNECTION LOST, and the Reconnect button, once with the treadmill out of reach and once on the moving belt (the heading must then say that it moves and at which set speed).
