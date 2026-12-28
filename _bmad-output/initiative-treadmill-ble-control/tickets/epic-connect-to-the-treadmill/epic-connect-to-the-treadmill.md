---
type: epic
title: "Connect to the treadmill"
parent: initiative-treadmill-ble-control
covers: [R1]
sources:
  - _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md
  - docs/prd.md
  - docs/hardware/fs-9f1b07.md
companions: []
after: []
status: done
refined: true
risk: medium
---

# Connect to the treadmill

## Description

Find, connect to and hold a connection to `FS-9f1b07`, log its real GATT layout and raw notifications, and record its reported limits. It sends no commands.

## Outcome

The owner sees their treadmill talking to the Mac, and the project knows exactly how this unit speaks.

## Requirements

- R1 (parent R1; docs/prd.md Story 1.2): A scan lists nearby devices with name and address, flags `FS-` and `LJJ-` names, and the owner picks one by index or exact name.
- R2 (parent R1; docs/prd.md Story 1.3): On connect, every service and characteristic with its properties is logged; the write and notify channels are picked from the known UUID sets, with a config fallback when ambiguous.
- R3 (parent R1; docs/prd.md Story 1.3): The app subscribes to notifications and prints live raw frames.
- R4 (parent R1; OQ-1): The real service, write and notify UUIDs of `FS-9f1b07` are recorded in the project.
- R5 (parent R1; OQ-3, OQ-4): The device's reported speed limits and its lack of incline are recorded in the project.

## Constraints

- C1 (parent C4): No QDomyos-Zwift code is copied; protocol facts come from docs/prd.md Appendix A, the published FTMS specification and the hardware record.
- C2 (docs/prd.md Technical Assumptions): Python with `bleak` and `pytest`, run from source on macOS.

## Done when

- The app connects to the real `FS-9f1b07` and prints its live raw frames.
- The channels, reported speed limits and lack of incline are recorded where Epic 2 reads them.

## Boundaries

- Belongs to Epic 2: checking the signals against the moving belt (OQ-2), frame codec, commands, the start-speed gate, disconnect handling and reconnect.
- Out: sending any control command from the app in this epic.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md, Requirements R1
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, Epic map E01, Deferred decisions and risks
- prd — docs/prd.md, Stories 1.1–1.3, Appendix A

## Notes

- Decision: 2026-12-27 — epic done, confirmed by the owner: the app connects to the real treadmill and prints its live frames (story 1, done), and the channels, reported speed limits and lack of incline are recorded in docs/hardware/fs-9f1b07.md. Spike 2 was dropped.
- Decision: 2026-12-27 — spike 2 dropped; R5 is met by the hardware record story 1 wrote (docs/hardware/fs-9f1b07.md), and the frame check (OQ-2) moves to Epic 2's belt test.
- Decision: 2026-12-27 — the owner accepted story 1 as done.
- Decision: 2026-12-01 — no epic PRD; the parent PRD's saved items and the original Stories 1.1–1.3 settle this epic at personal stakes.
- Decision: 2026-12-01 — project setup folded into story 1 rather than a standalone setup story.
