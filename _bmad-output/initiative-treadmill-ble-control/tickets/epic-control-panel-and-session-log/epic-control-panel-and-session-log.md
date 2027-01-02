---
type: epic
title: "Control panel and session log"
parent: initiative-treadmill-ble-control
covers: [R3]
sources:
  - _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md
  - _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md
  - docs/prd.md
  - docs/hardware/fs-9f1b07.md
companions:
  - _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/imports/stitch-pacedeck-2027-01-01.html
after: []
refined: true
risk: high
---

# Control panel and session log

## Description

A desktop window with the controls and live readings, plus one CSV log per workout, so a workout does not need the terminal. The CSV is also where all three initiative goals are measured.

## Outcome

The owner runs a whole workout from a window and afterwards has a CSV that shows whether speed changes stuck, how fast Stop was, and whether the connection held.

## Requirements

- R1 (parent R3; UJ-1): The owner starts, changes speed and stops from a window that shows the state, set speed, time and every message, and goes again after a break without reopening it.
- R2 (parent R3; UJ-2, INV-2, OKR-2): Stop is visually distinct, always enabled and written within 500 ms, and leaving the window never leaves a belt running that this app started, as long as it is connected.
- R3 (parent R3; UJ-1): The owner finds, picks and confirms the real treadmill in the window, and is told to close other apps that use its Bluetooth.
- R4 (parent R3; UJ-3): The window shows the state of the connection, says at once when it is lost, and lets the owner reconnect.
- R5 (parent R3; OKR-1, OKR-2, OKR-3): Each workout leaves one CSV in a configurable folder, with its runs marked and enough in it to read the three goals. A logging failure is shown and never blocks control.
- R6 (parent R3): Distance is estimated from set speed and running time, is labelled as an estimate, and can be corrected in the config.
- R7 (parent R3; UJ-1): A full workout runs from the window on the real treadmill.

## Constraints

- C1 (parent C1, C2): The window only calls Epic 2's control. It never builds or writes a command itself, so the speed cap, the start-speed gate and the way Stop is repeated and confirmed hold unchanged.
- C2 (epic-drive-the-treadmill C4): Automated builds and tests never connect to the real treadmill. Only the owner, present at the treadmill, runs anything that can move the belt.
- C3 (owner, 2026-12-31): The window is built with PySide6, on the owner's Intel Mac with macOS 13.
- C4: Every test of the window runs without a screen and without a person.

## Done when

- A full workout (connect, start, speed changes, stop) runs from the window on the real treadmill.
- Each workout leaves a CSV in a configurable folder with timestamped readings, commands, stop timing and disconnects, enough to read OKR-1 to OKR-3.
- Emergency stop is visually distinct and always enabled; a logging failure is shown but never blocks control.

## Boundaries

- Belongs to Epic 2: the commands, gate, cap, Stop and reconnect logic the window calls.
- Out: pause and resume (the treadmill ignores them), incline, auto-reconnect, workout programs, charts, a packaged installer, a phone or web client.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md, Requirements R3, Constraints C1 and C2, Done when
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, OKRs, Journeys, Epic map E03
- prd — docs/prd.md, Stories 4.1 and 4.2 (pause and incline no longer apply)
- hardware — docs/hardware/fs-9f1b07.md, Belt test over FitShow
- design — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/imports/stitch-pacedeck-2027-01-01.html (the owner's Google Stitch export; for the look only)

## Notes

- Decision: 2026-12-27 — incline removed; the treadmill has none.
- Decision: 2026-12-31 — distance is an estimate, configurable so that the owner can correct it after the final real test (owner). The treadmill reported a distance of 0 in all 12 real belt recordings of 2026-12-30 and 2026-12-31.
- Decision: 2026-12-31 — one CSV per workout, with each run marked inside it (owner).
- Decision: 2026-12-31 — the window uses PySide6 (owner).
- Decision: 2026-12-31 — 3.1 to 3.4 are approved for unattended building, at the owner's request. This comes before the first real run of 2.3; what that run changes is fixed afterwards.
- Decision: 2026-12-31 — 3.1 to 3.5 form one line, because they all change the window. Only 3.4 waits for 2.4 (reconnect), so 3.1 to 3.3 can be built before it.
- Decision: 2026-12-31 — no epic PRD, UX or architecture document, at personal stakes, as for the initiative.
- Decision: 2027-01-01 — the window gets the owner's Google Stitch design, as story 3.6 (owner). It is built before 3.5, so that the real workout is done once, in the final window, and after 2.9, which changes the same run and its warnings. Only the look comes from the design: the requirements above do not change, and C3 (PySide6) holds.
- Assumption: a workout lasts from the first start until the window is closed.
- Source conflict: both PRDs list pause, and the initiative PRD still says control goes over FTMS. The dated decisions here and in Epic 2 win until the PRDs are updated.
- Waits on epic-drive-the-treadmill because: the window calls its commands and shows its readings.
