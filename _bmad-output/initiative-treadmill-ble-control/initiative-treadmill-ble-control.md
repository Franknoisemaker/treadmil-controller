---
type: initiative
title: "Change the treadmill's speed from the Mac, reliably"
parent: none
sources:
  - _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md
  - docs/prd.md
companions:
  - _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md
after: []
risk: high
---

# Change the treadmill's speed from the Mac, reliably

## Description

A from-scratch macOS desktop app that drives the owner's FitShow `FS-9f1b07` treadmill over its proprietary BLE protocol: connect, start, stop, pause, speed and incline, with live telemetry and a per-session CSV log. It replaces the lost vendor app and works around the firmware quirk that drops speed commands sent during the start countdown. Built from the initiative PRD and the original PRD's protocol reference.

## Outcome

The treadmill's owner changes speed and incline from their Mac and the changes stick (OKR-1), stop is immediate (OKR-2), and the connection holds through a workout (OKR-3).

## Requirements

- R1 (E01): The owner finds, connects to and holds a connection to `FS-9f1b07` and sees its live raw frames; the real GATT layout and the answers to OQ-1..OQ-4 are recorded in the project.
- R2 (E02): The owner starts, stops, pauses and changes speed and incline from the app; a speed set after RUNNING visibly changes the belt; emergency stop and manual reconnect work.
- R3 (E03): The owner runs a full workout from a desktop window with live telemetry, and each session leaves a CSV log.

## Constraints

- C1 (INV-1): No speed above the configured max is ever sent, enforced at the single write point.
- C2 (INV-2): Stop is reachable from any state and bypasses the start-speed gate and any queue, within OKR-2 Passable (< 500 ms).
- C3 (INV-3): No incline above the configured max is ever sent, enforced at the same single write point.
- C4 (INV-4): The FitShow protocol is reimplemented from documented facts only; no QDomyos-Zwift (GPLv3) code is copied.

## Done when

- OKR-1 Speed changes stick: at least 90% of speed/incline commands sent while RUNNING are reported applied within 5 s (reported speed within 0.1 of target), read from the session log.
- OKR-2 Stop is immediate: emergency stop to Stop frame written < 500 ms in session-log timestamps.
- OKR-3 Connection holds: at least 4 of 5 workouts of 20+ min end with no unplanned disconnect in the session log.
- A full workout (UJ-1) runs from the desktop window on the real treadmill and leaves a CSV behind.

## Boundaries

- Out: support for any treadmill other than `FS-9f1b07`.
- Later: auto-reconnect, packaged installer, Windows/Linux, Web Bluetooth or phone client (triggers in the PRD's Scope).
- macOS only (owner's Intel Mac, Ventura), run from source.
- Touch point: macOS Bluetooth via `bleak` — scan, connect, GATT writes and notifications; owner: epic-connect-to-the-treadmill
- Touch point: local disk — session CSV files and config; owner: epic-control-panel-and-session-log
- Tracer path: scan and connect (E01) → start, wait for RUNNING, set speed (E02) → same from the window with a CSV left behind (E03).

## References

- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, sections OKRs, Invariants, Shared nouns and seams, Journeys, Epic map
- prd — docs/prd.md, Appendix A (FitShow BLE protocol reference)

## Notes

- Assumption: The initiative closes when OKR-1..OKR-3 each read at least Passable in the session log; Good and Excellent remain targets.
- Open question: OQ-1..OQ-4 (real UUIDs, INFO/DATA frame layout, incline scale, device limits) are unanswered; E01 settles them and E02's device-specific work waits.
- Decision: 2026-12-01 — epic split adopted verbatim from the PRD epic map (E01..E03).
- Decision: 2026-12-01 — no architecture spine (Winston) and no UX system (Sally) for now; personal stakes.
