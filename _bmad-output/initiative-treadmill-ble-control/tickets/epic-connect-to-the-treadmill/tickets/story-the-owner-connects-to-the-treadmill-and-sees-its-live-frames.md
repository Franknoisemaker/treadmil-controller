---
id: 1
type: story
title: "The owner connects to the treadmill and sees its live frames"
parent: epic-connect-to-the-treadmill
covers: [R1, R2, R3, R4]
after: []
refined: true
hitl: true
risk: medium
---

# The owner connects to the treadmill and sees its live frames

## Description

From a fresh checkout the owner runs the app, picks `FS-9f1b07` from a scan, and sees its services, the chosen channels and live raw frames. It sets up the project skeleton the other stories build on, and records the real UUIDs that Epic 2 wires to. The owner runs the hardware checks beside the powered treadmill, with other Bluetooth apps (FitShow, Kinomap) closed.

## Requirements

1. **The project runs from a fresh checkout** (R1)
   **Given** a fresh clone on the owner's Mac
   **When** the owner follows the README's install and run steps
   **Then** dependencies (`bleak`, `pytest`) install from the declared project file and the app starts without error
   **And** `pytest` runs and passes

2. **The scan flags the treadmill** (R1)
   **Given** the treadmill is powered and no other app holds its Bluetooth link
   **When** the owner runs the scan
   **Then** nearby devices are listed with name and address
   **And** devices whose name starts with `FS-` are visibly flagged, `FS-9f1b07` among them

3. **The owner picks a device** (R1)
   **Given** a scan listing one or more `FS-` devices
   **When** the owner selects by list index, or by exact name
   **Then** the app proceeds to connect to that device and no other

4. **Nothing found is reported, not crashed on** (R1)
   **Given** the treadmill is off, or no device matches the name given
   **When** the owner scans or selects
   **Then** the app says no matching device was found and exits cleanly

5. **The GATT layout is logged** (R2)
   **Given** a connection to `FS-9f1b07`
   **When** service discovery completes
   **Then** every service UUID is logged, and under it every characteristic UUID with its properties (read, write, write-without-response, notify)

6. **Channels are picked automatically, with a config fallback** (R2)
   **Given** the discovered layout
   **When** exactly one write characteristic from the known set (`ffe1`, `fff2`, `ae01`) and one notify characteristic from (`ffe4`, `fff1`, `ae02`) are present
   **Then** the app picks them and logs which it picked
   **And** when none or several match, the app says so and uses the write and notify UUIDs from config instead, or exits with that message if config has none

7. **Live raw frames print** (R3)
   **Given** the notify channel is picked
   **When** the app subscribes and the treadmill sends notifications
   **Then** each notification prints as timestamped hex bytes, unparsed, until the owner stops the app

8. **The real UUIDs are recorded** (R4)
   **Given** a successful run on the real treadmill
   **When** the story closes
   **Then** `docs/hardware/fs-9f1b07.md` records the service, write and notify UUIDs found, and a sample of raw frames

## Boundaries

- Must not send any command to the treadmill: this story only listens.
- Protocol facts come from docs/prd.md Appendix A only; no QDomyos-Zwift code (epic C1).

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-connect-to-the-treadmill/epic-connect-to-the-treadmill.md, Requirements R1–R4
- prd — docs/prd.md, Stories 1.1–1.3, Appendix A "Transport / GATT layout"

## Notes

- Decision: 2026-12-01 — hardware facts live in `docs/hardware/fs-9f1b07.md` (captures in `docs/hardware/captures/`), which Epic 2 reads.
