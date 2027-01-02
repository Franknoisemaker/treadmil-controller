---
type: epic
title: "Drive the treadmill"
parent: initiative-treadmill-ble-control
covers: [R2]
sources:
  - _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md
  - _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md
  - docs/prd.md
  - docs/hardware/fs-9f1b07.md
companions:
  - _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md
  - _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md
after: []
refined: true
risk: high
---

# Drive the treadmill

## Description

Start, stop and change speed from the terminal over FitShow, with the speed cap and emergency stop, proven on the real belt. No app has yet been seen changing this belt's speed, so the epic opens with a rehearsal on a simulated treadmill and then a test on the real belt. Everything after that waits for the result.

## Outcome

The owner sets a speed from the Mac and the running belt changes, and stop works at once while the app is connected.

## Requirements

- R1 (parent R2; UJ-1): The owner starts, stops and sets a speed from 1.6 to 10.0 km/h, to within 0.1 km/h, over the treadmill's FitShow channel, and sees whether the treadmill obeyed each command.
- R2 (parent R2; INV-1): No speed above the cap is ever written, whatever the caller asked for. The cap is 10.0 km/h or the owner's lower setting.
- R3 (parent R2; INV-2, OKR-2): Stop works from any state while connected, goes ahead of the start-speed gate and anything queued, and is written within 500 ms.
- R4 (parent R2; OQ-2): The owner sees live speed, distance and elapsed time, read over FTMS, and a named treadmill state.
- R5 (parent R2; OQ-2, OQ-5, OQ-6): The hardware record says, with captured frames, whether the belt obeys start, target speed and stop, which signals mark each state, whether a countdown drops speed commands, and what the belt does when Bluetooth drops.
- R6 (parent R2; docs/prd.md Story 2.4): A speed asked for before the belt is running is held and sent once it runs, and cancelled by a stop.
- R7 (parent R2; UJ-3): A dropped connection is detected and reported at once, and the owner reconnects without restarting the app.
- R8 (parent R2; OKR-1, OKR-2, OKR-3): Commands, reported speeds, stop times and disconnects are recorded with timestamps, ready for Epic 3 to write to the session log.

## Constraints

- C1 (parent C1): Every write to the treadmill goes through one point, and the speed cap is enforced there.
- C2 (parent C4): The protocol comes from the FTMS specification (readings) and documented facts about FitShow (commands); no QDomyos-Zwift code is copied.
- C3 (docs/prd.md NFR6): The code that builds commands and reads frames has no Bluetooth dependency, so it is tested without hardware.
- C4 (owner, 2026-12-27): Automated builds and tests never connect to the real treadmill. Only the owner, present at the treadmill, runs anything that can move the belt.
- C5 (owner, 2026-12-27; bytes changed 2026-12-28): The belt test runs with the owner beside the belt, never on it, and the power plug within arm's reach. The plug cannot be tried in advance, because nothing but this app can start the belt. The first run proves the plug, with Stop as backup. FitShow has no official specification to check against, so the owner is told before each real run which commands were never tried on this treadmill. Speed stays at 1.0 km/h until Stop from this app has worked once.

## Done when

- On the real belt, with the owner watching, a speed set from the app visibly changes the running belt and the reported speed is within 0.1 km/h of the target.
- On the real belt, Stop is written in under 500 ms from any state, ahead of the gate and any queued command.
- Tests at the single write point prove that no speed above the cap reaches the treadmill.
- A dropped connection is reported, and the owner reconnects without restarting the app.

## Boundaries

- Belongs to Epic 1: scan, connect, channel discovery and the reported limits.
- Belongs to Epic 3: the desktop window and the CSV session log.
- Out: pause and resume (the treadmill ignores the pause command), incline, FTMS control (the treadmill refuses it), auto-reconnect (later).
- If the belt ignores FitShow commands too, stop and bring the control path back to the owner. Do not try other command bytes unasked.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/initiative-treadmill-ble-control.md, Requirements R2, Constraints C1, C2, C4
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, Epic map E02, Deferred decisions and risks
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md (readings)
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md (commands and states)
- hardware — docs/hardware/fs-9f1b07.md, Limits and features, Sample raw frames, FTMS control: refused, FitShow channel: answers
- prd — docs/prd.md, Stories 2.4 and 3.1–3.3, Appendix A (FitShow)

## Notes

- Finding: 2026-12-31 — the owner cannot reach the power plug while walking on the belt.
- Open question: which physical stop can the owner reach from the belt, for example a rated switched extension lead or remote-controlled socket? It is settled, and tried on the moving belt, before anyone walks on it; no ticket waits for it.
- Decision: 2026-12-31 — when the terminal was closed and the treadmill stays on "stopping", the app ends by itself after a minute and sends nothing more (owner). Built in 2.4.
- Decision: 2026-12-27 — replanned around FTMS without incline after story 1.1's hardware findings.
- Decision: 2026-12-27 — the rehearsal (2.1) comes before the belt test (2.2), because the test needs the speed cap and Stop in place. 2.3 and 2.4 wait for the test's recording.
- Decision: 2026-12-27 — 2.4 follows 2.3 because both change the same connection and command code.
- Decision: 2026-12-27 — 2.2 to 2.4 stay as outlines until the belt test, which will shape them.
- Decision: 2026-12-28 — a longer rehearsal (2.5) with a repeated speed, pause and resume comes before the belt test (2.2), because 2.2 needs it to tell a dropped speed from an ignored one.
- Decision: 2026-12-28 — 2.2 to 2.4 are drafted now, at the owner's request. 2.3 and 2.4 stay unapproved until 2.2's results are in. This replaces the 2026-12-27 decision to keep them as outlines.
- Decision: 2026-12-28 — the belt test proves the plug first, in its first run at 1.0 km/h, with Stop as backup (C5).
- Decision: 2026-12-28 — control moves from FTMS to FitShow (owner). The real treadmill refused "take control" in four runs and answered a FitShow status question. FTMS stays for speed, distance and time. 2.6 rehearses this before the belt test (2.2). This replaces the 2026-12-27 decision to use FTMS only.
- Source conflict: the initiative PRD still says control goes over FTMS and FitShow is silent (Problem, Command, Seams, E02, Decisions). The decision above wins until the PRD is updated.
- Open question: the original PRD says the FitShow app could start this belt, the owner says it cannot. Did it ever? If it never did, FitShow commands may be refused as well; 2.2 finds out.
- Decision: 2026-12-30 — after the first real runs over FitShow, the Stop fix (2.7) comes before the rest of the belt test (2.2): repeated Stops were followed by a reported new start.
- Decision: 2026-12-31 — the belt test (2.2) is closed. Its two open checks, 10 tape passes at 3.2 km/h and Stop during the countdown, are done in the first real run of 2.3, before anyone walks on the belt.
- Decision: 2026-12-30 — the treadmill counts in miles per hour (tape measurement by the owner), so the slowest speed is 1.6 km/h. The cap stays a real 10.0 km/h. The fix (2.8) comes before the rest of the belt test (2.2) and 2.3.
- Decision: 2026-12-30 — pause and resume are left out (owner), because the treadmill ignores the pause command. To take a break, the owner stops and starts again.
- Source conflict: the initiative PRD and docs/prd.md still list pause and resume. The decision above wins until they are updated.
- Decision: 2026-12-27 — the physical stop is the power plug (OQ-6, first part).
- Decision: 2026-12-27 — the FitShow app cannot start the belt (owner), so the plug cannot be tried before this app first moves it; C5 changed accordingly.
- Decision: 2026-12-27 — no epic PRD; the parent PRD settles this epic at personal stakes.
- Decision: 2027-01-01 — 2.9 is added (owner): the screen stays on during every run, and a late "idle" report no longer ends a good run (DW-10). The real workout from the window (3.5) waits for it.
- Waits on epic-connect-to-the-treadmill because: it needs the connection and the recorded channels and limits.
