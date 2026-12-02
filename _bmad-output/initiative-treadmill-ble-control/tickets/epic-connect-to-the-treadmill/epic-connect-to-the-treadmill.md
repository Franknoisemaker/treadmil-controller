---
type: epic
title: "Connect to the treadmill"
parent: initiative-treadmill-ble-control
covers: [R1]
sources:
  - _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md
  - docs/prd.md
companions: []
after: []
refined: true
risk: medium
---

# Connect to the treadmill

## Description

Find, connect to and hold a connection to `FS-9f1b07`, log its real GATT layout and raw notifications, and answer the hardware questions Epic 2's device-specific work depends on. Lowers the initiative's main risk early by capturing real traffic.

## Outcome

The owner sees their treadmill talking to the Mac, and the project knows exactly how this unit speaks.

## Requirements

- R1 (parent R1; docs/prd.md Story 1.2): A scan lists nearby devices with name and address, flags `FS-` names, and the owner picks one by index or exact name.
- R2 (parent R1; docs/prd.md Story 1.3): On connect, every service and characteristic with its properties is logged; the write and notify channels are picked from the known UUID sets, with a config fallback when ambiguous.
- R3 (parent R1; docs/prd.md Story 1.3): The app subscribes to notifications and prints live raw frames.
- R4 (parent R1; OQ-1): The real service, write and notify UUIDs of `FS-9f1b07` are recorded in the project.
- R5 (parent R1; OQ-2..OQ-4): The INFO/DATA frame layout, the incline scale and the device's max speed and incline are recorded in the project.

## Constraints

- C1 (parent C4): No QDomyos-Zwift code is copied; protocol facts come from docs/prd.md Appendix A only.
- C2 (docs/prd.md Technical Assumptions): Python with `bleak` and `pytest`, run from source on macOS.

## Done when

- The app connects to the real `FS-9f1b07` and prints its live raw frames.
- All four hardware answers (UUIDs, frame layout, incline scale, limits) are recorded where Epic 2 reads them.

## Boundaries

- Belongs to Epic 2: frame codec, commands, the start-speed gate, disconnect handling and reconnect.
- Out: sending any control command from the app in this epic.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md, Requirements R1
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, Epic map E01, Deferred decisions and risks
- prd — docs/prd.md, Stories 1.1–1.3, Appendix A

## Notes

- Decision: 2026-12-01 — no epic PRD; the parent PRD's saved items and the original Stories 1.1–1.3 settle this epic at personal stakes.
- Decision: 2026-12-01 — project setup folded into story 1 rather than a standalone setup story.
