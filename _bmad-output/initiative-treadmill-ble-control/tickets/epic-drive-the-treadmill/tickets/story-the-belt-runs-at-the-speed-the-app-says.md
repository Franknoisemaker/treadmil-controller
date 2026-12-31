---
id: 8
type: story
title: "The belt runs at the speed the app says"
parent: epic-drive-the-treadmill
covers: [R1, R2, R4]
after: [7]
refined: true
hitl: false
risk: high
---

# The belt runs at the speed the app says

## Description

Asked for 1.0 km/h, the real belt ran at about 1.6 km/h, which is 1 mile per hour. This treadmill counts in tenths of a mile per hour, although its range answer (1.0 to 10.0) looks like km/h. The app's limit of 10 km/h would really be 16. This corrects every speed the app sends, shows and limits, before the whole run (2.3) is built.

## Requirements

1. **Speeds are sent in the treadmill's own unit** (R1)
   **Given** a simulated treadmill that, like the real one, answers `50 02 64 0a 00` and moves its belt at tenths of a mile per hour
   **When** the owner asks for any speed from 1.6 to 10.0 km/h in 0.1 steps
   **Then** the simulated belt runs within 0.1 km/h of it
   **And** 1.6 km/h is sent as `0a`

2. **The cap is a real 10 km/h** (R2)
   **Given** the cap of 10.0 km/h, or a lower one set in config
   **When** any part of the app asks for a speed at or above it, also with a frame handed straight to the write point
   **Then** the byte written is never above the cap once converted to km/h, so never above `3e` (62)
   **And** the owner is told when a speed was lowered

3. **Speeds the belt cannot do are refused** (R1, R2)
   **Given** a requested speed below 1.6 km/h, or a configured cap below 1.7 km/h (1 mile per hour is slightly more than 1.6)
   **When** the owner starts a belt test
   **Then** the app says that the slowest speed is 1.6 km/h (1 mile per hour) and sends nothing

4. **Only the known range answer allows a start** (R2)
   **Given** simulated treadmills that answer the range question with `50 02 64 0a 00`, with any other range, or not at all
   **When** a belt test runs on each
   **Then** the first is taken as miles per hour and starts
   **And** on the others the app explains why and ends without sending start

5. **Shown speeds are real ones** (R4)
   **Given** the recordings of 2026-12-30, in which the treadmill reports `64 00` on `2acd`
   **When** they are replayed
   **Then** the app shows the set speed as 1.6 km/h, not 1.0
   **And** new recordings keep the raw bytes and name the unit

6. **The belt tests use speeds that exist** (R1)
   **Given** the short and the longer belt test
   **When** the owner runs them without choosing a speed
   **Then** the short one asks for 1.6 km/h, and the longer one for 2.4 km/h twice and then 2.0
   **And** the watch for a belt that is too fast compares like with like, so a normal run is not stopped

7. **The safety texts say what is known** (R4)
   **Given** the owner chooses a real run or the real status check
   **When** the safety conditions are shown
   **Then** they give speeds in real km/h, and no longer say that the power plug or the range question was never tried

## Boundaries

- Must not connect to the real treadmill during the build or in any test (epic C4).
- Must not change: how Stop is sent, repeated and confirmed (2.7), the typed confirmation, and what `scan` and `listen` do.
- Must not change: old recordings and what the hardware record says was seen.
- Out: pause and resume, which 2.3 removes from the longer test.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Requirements R1, R2, R4, Constraints C1–C5
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md, Commands
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md, Treadmill data
- hardware — docs/hardware/fs-9f1b07.md, Second sitting
- prd — docs/prd.md, FR6 and Appendix A (speed in tenths of a mile per hour)

## Notes

- Decision: 2026-12-30 — the owner approved this ticket.
- Assumption: the factor is the same at every speed. It was measured only at the slowest one; 2.2 checks a second speed after this fix.
- Assumption: 2.4 and 2.0 km/h for the longer test, because its 1.5 is below what the belt can do.
- High risk: a mistake here makes the belt 60% too fast or lets it pass the cap. Extra check: before anyone walks on the belt, the owner times 10 passes of the tape at 1.6 and at 3.2 km/h (2.2).
- This replaces 2.6's rule that a range of 1.0 to 10.0 means km/h.
