---
type: epic
title: "Control panel and session log"
parent: initiative-treadmill-ble-control
covers: [R3]
sources:
  - _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md
companions: []
after: []
refined: false
risk: medium
---

# Control panel and session log

## Description

A desktop window with the controls and live telemetry, plus a per-session CSV log, so a workout does not need the terminal. The CSV is also where all three initiative goals are measured.

## Outcome

The owner runs a whole workout from a window and afterwards has a CSV that shows whether speed changes stuck, how fast stop was, and whether the connection held.

## Done when

- A full workout (connect, start, speed changes, pause, stop) runs from the window on the real treadmill.
- Each session leaves a CSV in a configurable folder with timestamped telemetry, commands, stop timing and disconnect events, enough to read OKR-1..OKR-3.
- Emergency stop is visually distinct and always enabled; a logging failure is shown but never blocks control.

## Boundaries

- Belongs to Epic 2: the commands, gate, clamps and reconnect logic the window calls.
- Out: packaged installer, phone or web client (later).

## References

- parent — _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md, Requirements R3, Done when
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, Epic map E03 (saved items), OKRs
- prd — docs/prd.md, Stories 4.1–4.2

## Notes

- Decision: 2026-12-27 — incline removed; the treadmill has none.
- Waits on epic-drive-the-treadmill because: the window calls its commands and shows its parsed telemetry.
