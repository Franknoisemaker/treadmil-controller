---
id: 6
type: story
title: "The owner rehearses the belt test with FitShow commands"
parent: epic-drive-the-treadmill
covers: [R1, R2, R3, R4]
after: [5]
refined: true
hitl: false
risk: high
---

# The owner rehearses the belt test with FitShow commands

## Description

The treadmill refuses control over FTMS but answers on its FitShow channel. Both belt tests, the short and the longer one, now send FitShow commands and still read speed, distance and time over FTMS. Everything is rehearsed on a simulated treadmill; the real belt test (2.2) then runs it.

## Requirements

1. **The speed range can be asked without moving anything** (R1)
   **Given** the FitShow status check
   **When** the owner runs it
   **Then** it also asks for the speed range, and shows and records the raw answer and the unit it points to
   **And** it still cannot send any command

2. **The speed unit is proven before the belt starts** (R2)
   **Given** simulated treadmills whose range answer means km/h, means miles per hour, fits neither, or never comes
   **When** a belt test runs on each
   **Then** the first two are sent speeds in their own unit, and each reaches the speed asked for to within 0.1 km/h
   **And** on the other two the app explains why and ends without sending start

3. **Both belt tests run over FitShow** (R1)
   **Given** no treadmill and no Bluetooth
   **When** the owner runs the short or the longer belt test
   **Then** it goes through the same steps, speeds and hold times as before, without the step that takes control
   **And** every command is a FitShow frame, and nothing is ever written to the FTMS control point

4. **The owner sees what each command did** (R1, R4)
   **Given** a belt test in progress
   **When** a command is sent
   **Then** the app prints any answer in raw bytes, and the state the treadmill reports afterwards
   **And** the live speed and the named state (idle, countdown, running, paused, stopped) stay visible, whatever the form of the answers

5. **No speed above the cap is written** (R2)
   **Given** either speed unit, and a cap that falls between two steps of it
   **When** a speed at or above the cap is asked for
   **Then** the speed written is never above the cap once converted back to km/h

6. **Stop goes first and is repeated** (R3)
   **Given** any moment after start was sent, including a countdown, a pause and an unanswered command
   **When** the owner presses Ctrl-C, the test ends, or something fails
   **Then** Stop is the next command written, within 500 ms, and nothing but Stop is sent afterwards
   **And** Stop is sent again until it is confirmed; after 5 seconds without that, the app tells the owner to pull the power plug and goes on trying while connected

7. **"Stopped" is only said when it is true** (R3, R4)
   **Given** simulated treadmills that accept Stop but let a countdown run on, or keep the belt running
   **When** Stop is sent
   **Then** the app does not say the belt has stopped while the treadmill reports a countdown, a running belt or a speed above 0, or no longer reports its state or speed
   **And** if the belt starts to move within 10 seconds after Stop seemed confirmed, the app sends Stop again and tells the owner to pull the plug

8. **A belt that is too fast is stopped** (R2, R3)
   **Given** a simulated treadmill that runs 60% faster than asked
   **When** its reported speed stays more than 0.3 km/h above the last speed asked for during 3 seconds
   **Then** the app names both speeds, sends Stop and exits with an error
   **And** slowing down normally to a lower speed does not count as too fast

9. **A dropped speed can still be told from an ignored one** (R4)
   **Given** simulated treadmills that apply speeds at once, drop them during a countdown, or never apply them
   **When** the longer test runs on each
   **Then** the recordings differ in the speed reported after the first and the second request for 2.0 km/h

10. **A state that does not allow a start ends the test** (R1)
    **Given** a treadmill that reports an error, the safety key, a running belt, or no state at all
    **When** a belt test begins
    **Then** the app says what was reported and ends without sending start

11. **The real treadmill still needs a person** (R1)
    **Given** the owner chooses a belt test on the real treadmill
    **When** the app is about to connect
    **Then** it shows the safety conditions and waits for the typed confirmation, as before
    **And** the conditions say that these commands have never been tried on this treadmill, and that Stop may not work

12. **Everything is recorded** (R4)
    **Given** any belt test, finished or cut short
    **When** it ends
    **Then** its recording holds, with timestamps, every question, command, answer, state and reported speed in raw bytes, the unit used, and the time from each Stop action to its write

## Boundaries

- Must not connect to the real treadmill during the build or in any test (epic C4).
- Must not change: what `scan` and `listen` do, the refusal of bad speeds, the typed confirmation, and the exit code 0 only after a confirmed Stop.
- Out: live control by the owner, holding a speed until the belt runs, and retrying commands other than Stop (2.3); FTMS control.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Requirements R1–R4, Constraints C1–C5
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md, Treadmill data
- hardware — docs/hardware/fs-9f1b07.md, FTMS control: refused, FitShow channel: answers
- guide — README.md, Belt test, FitShow status check

## Notes

- Decision: 2026-12-28 — the owner agreed to control the belt over FitShow.
- Decision: 2026-12-28 — without a clear speed unit the belt is not started at all, not even at the treadmill's own first speed.
- Decision: 2026-12-28 — the owner approved the limits in criteria 6 to 8 (5 seconds, 10 seconds, 0.3 km/h for 3 seconds).
- Assumption: Pause is `53 06`; the other code is not tried automatically.
- High risk: these commands move the real belt next. Extra check: the owner reads through one recorded rehearsal of each test before 2.2.
- From 2.1 and 2.5: DW-1 and DW-3 in deferred-work.md (Stop confirmed too early) are covered by criterion 7.
