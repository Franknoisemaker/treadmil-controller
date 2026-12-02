---
type: epic
title: "Drive the treadmill"
parent: initiative-treadmill-ble-control
covers: [R2]
sources:
  - _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md
companions: []
after: []
refined: false
risk: high
---

# Drive the treadmill

## Description

Start, stop, pause and change speed and incline from the app, with the start-speed gate, safety clamps and emergency stop, proven on the real belt. Merges the original PRD's protocol core and live control epics, because the protocol core cannot be seen working on its own. Hardware-independent parts (frame codec, checksum, gate) start in parallel with Epic 1; device-specific encoding and parsing wait for Epic 1's answers.

## Outcome

The owner sets a speed from the Mac after the belt reaches RUNNING and the belt changes, and stop always works at once.

## Done when

- A speed set after RUNNING visibly changes the real belt, and reported speed is within 0.1 of target.
- Emergency stop writes the Stop frame in under 500 ms from any state, ahead of the gate and any queued command.
- No speed or incline above the configured limits ever reaches the wire, proven by tests at the single write point.
- A dropped connection is detected and reported, and the owner reconnects without restarting the app.

## Boundaries

- Belongs to Epic 1: scan, connect, channel discovery and the hardware answers.
- Belongs to Epic 3: the desktop window and the CSV session log.
- Out: auto-reconnect (later).

## References

- parent — _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md, Requirements R2, Constraints C1–C4
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, Epic map E02 (saved items), Deferred decisions and risks
- prd — docs/prd.md, Stories 2.1–2.4 and 3.1–3.3, Appendix A

## Notes

- Waits on epic-connect-to-the-treadmill because: device-specific encoding and parsing need the real UUIDs, frame layout, incline scale and limits.
