---
type: initiative
title: "Change the treadmill's speed from the Mac, reliably"
parent: none
sources:
  - _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md
  - docs/prd.md
  - docs/hardware/fs-9f1b07.md
companions:
  - _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md
after: []
status: in-progress
risk: high
---

# Change the treadmill's speed from the Mac, reliably

## Description

A from-scratch macOS desktop app that drives the owner's `FS-9f1b07` treadmill (advertised as `LJJ-071B9F`) over Bluetooth, with commands on its FitShow channel and readings over the standard Fitness Machine Service (FTMS): connect, start, stop, pause and speed, with live telemetry and a per-session CSV log. It replaces the lost vendor app. The treadmill has no console and no incline. Built from the initiative PRD and the hardware record.

## Outcome

The treadmill's owner changes speed from their Mac and the changes stick (OKR-1), stop is immediate (OKR-2), and the connection holds through a workout (OKR-3).

## Requirements

- R1 (E01): The owner finds, connects to and holds a connection to `FS-9f1b07` and sees its live raw frames; the real GATT layout, the reported speed limits and the lack of incline (OQ-1, OQ-3, OQ-4) are recorded in the project.
- R2 (E02): The owner starts, stops and changes speed from the app over the FitShow channel; a speed set from the app visibly changes the running belt; emergency stop and manual reconnect work.
- R3 (E03): The owner runs a full workout from a desktop window with live telemetry, and each session leaves a CSV log.

## Constraints

- C1 (INV-1): No speed above 10.0 km/h, the device's reported maximum, or the owner's lower setting is ever sent, enforced at the single write point.
- C2 (INV-2): Stop is reachable from any state and bypasses the start-speed gate and any queue, within OKR-2 Passable (< 500 ms).
- C3 (INV-3): Retired 2026-12-27; the treadmill has no incline. The id is not reused.
- C4 (INV-4): The treadmill protocol is implemented from the published FTMS specification and documented facts about FitShow only; no QDomyos-Zwift (GPLv3) code is copied.

## Done when

- OKR-1 Speed changes stick: at least 90% of speed commands sent while running are reported applied within 5 s (reported speed within 0.1 km/h of target), read from the session log.
- OKR-2 Stop is immediate: emergency stop to Stop command written < 500 ms in session-log timestamps.
- OKR-3 Connection holds: at least 4 of 5 workouts of 20+ min end with no unplanned disconnect in the session log.
- A full workout (UJ-1) runs from the desktop window on the real treadmill and leaves a CSV behind.

## Boundaries

- Out: support for any treadmill other than `FS-9f1b07`.
- Later: auto-reconnect, packaged installer, Windows/Linux, Web Bluetooth or phone client (triggers in the PRD's Scope).
- macOS only (owner's Intel Mac, Ventura), run from source.
- Touch point: macOS Bluetooth via `bleak` — scan, connect, GATT writes and notifications; owner: epic-connect-to-the-treadmill
- Touch point: local disk — session CSV files and config; owner: epic-control-panel-and-session-log
- Tracer path: scan and connect (E01) → start, wait for running, set speed (E02) → same from the window with a CSV left behind (E03).

## References

- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, sections OKRs, Invariants, Shared nouns and seams, Journeys, Epic map
- hardware — docs/hardware/fs-9f1b07.md, Channels, Limits and features
- prd — docs/prd.md, the original PRD; its Appendix A is the reference for FitShow commands

## Notes

- Assumption: The initiative closes when OKR-1..OKR-3 each read at least Passable in the session log; Good and Excellent remain targets.
- Decision: 2026-12-31 — the belt test answered OQ-2, OQ-5 and OQ-6: the belt obeys FitShow start, speed and Stop; it drops speeds sent during its 3 s countdown; its reported speed is only the one it is set to; and it runs on when Bluetooth drops. See docs/hardware/fs-9f1b07.md.
- Decision: 2026-12-01 — epic split adopted verbatim from the PRD epic map (E01..E03).
- Decision: 2026-12-27 — replanned after story 1.1's hardware findings: FTMS only, no incline, speed cap 10.0 km/h, physical stop is the power plug. See the PRD's Decisions.
- Decision: 2026-12-28 — control moves from FTMS to FitShow after the real treadmill refused FTMS control; see epic-drive-the-treadmill. This replaces "FTMS only" above.
- Decision: 2026-12-01 — no architecture spine (Winston) and no UX system (Sally) for now; personal stakes.
