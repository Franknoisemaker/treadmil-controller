---
id: 1
type: story
title: "The owner rehearses the belt test on a simulated treadmill"
parent: epic-drive-the-treadmill
covers: [R1, R2, R3, R4]
after: ['1.1']
refined: true
hitl: false
risk: high
---

# The owner rehearses the belt test on a simulated treadmill

## Description

One terminal command runs the whole belt test: take control, start, set a speed, hold it, stop. Here it runs against a simulated treadmill, so nothing moves. It builds the speed cap, Stop and the recording that the real belt test (2.2) relies on, and 2.2 runs this same command.

## Requirements

1. **The rehearsal runs from start to stop** (R1)
   **Given** no treadmill and no Bluetooth
   **When** the owner runs the belt test with no options
   **Then** it runs against the simulated treadmill and says so
   **And** it takes control, starts, sets 1.0 km/h, holds it for 20 seconds, stops, and prints each command with the treadmill's answer

2. **The bytes match the reference** (R1)
   **Given** a recorded rehearsal
   **When** its commands are compared with ftms-bytes.md
   **Then** take control, start, target speed, pause and stop are byte for byte the same, including 1.0 and 10.0 km/h
   **And** they are written to `2ad9`, and nothing is written to any other channel

3. **The cap holds at the point of writing** (R2)
   **Given** a cap of 10.0 km/h, or a lower one set in config
   **When** any part of the app asks for a higher speed
   **Then** the speed written is the cap, and the owner is told it was lowered
   **And** this holds for a target command handed straight to the write point

4. **Bad limits and speeds are refused** (R2)
   **Given** a configured cap that is above 10.0 km/h, below 1.0 km/h or not a number, or a requested speed below 1.0 km/h
   **When** the owner starts the test
   **Then** the app explains the problem and sends nothing

5. **Stop goes first** (R3)
   **Given** a rehearsal at any step, including while a command is unanswered or others are queued
   **When** the owner triggers Stop
   **Then** Stop is the next command written, within 500 ms, and the queued commands are cancelled
   **And** the recording shows the time from the action to the write

6. **Leaving always stops the belt** (R3)
   **Given** a rehearsal after start was sent
   **When** the test ends by Ctrl-C, an error, or a refused or unanswered command
   **Then** Stop is sent before the app exits
   **And** if Stop cannot be confirmed, the app tells the owner in plain words to pull the power plug

7. **A refusal ends the test** (R1)
   **Given** a simulated treadmill that refuses control, refuses a command or never answers
   **When** the test reaches that point
   **Then** the app names the command and the reason, and sends no further command except Stop
   **And** a write that fails is tried at most 3 times

8. **Treadmill data is read correctly** (R4)
   **Given** the idle capture and example frames built from ftms-bytes.md
   **When** they are read
   **Then** the idle frames give speed 0, distance 0, time 0 and state idle, and the examples give their known speed, distance, time and state
   **And** a short or unknown frame is reported with its raw bytes and does not stop the test

9. **Everything is recorded** (R4)
   **Given** any run, finished or cut short
   **When** it ends
   **Then** a file holds every command, answer and notification with its time, channel and raw bytes, and says whether the run was simulated
   **And** the file can be replayed in tests

10. **The real treadmill needs a person** (R1)
    **Given** the owner asks for the real treadmill instead of the simulated one
    **When** the app is about to connect
    **Then** it shows the belt test's safety conditions and waits for a typed confirmation
    **And** with no confirmation, or no interactive terminal, it exits without connecting

11. **Missing FTMS channels are reported** (R1)
    **Given** a device without the FTMS service or its `2ad9` or `2acd` channel
    **When** the test connects
    **Then** the app says what is missing and sends nothing

## Boundaries

- Must not connect to the real treadmill during the build or in any test (epic C4). Criteria 10 and 11 are tested with a stand-in connection.
- Must not change: `scan` and `listen` work as before, and `listen` still sends no command.
- Out: controlling a whole workout, the start-speed gate (2.3) and reconnecting (2.4).

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Requirements R1–R4, Constraints C1–C5
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md
- hardware — docs/hardware/fs-9f1b07.md, Limits and features, Sample raw frames
- capture — docs/hardware/captures/2026-12-27-idle-listen.txt

## Notes

- Decision: 2026-12-27 — a requested speed below 1.0 km/h is refused, not raised to 1.0.
- Decision: 2026-12-27 — the test holds its speed for 20 seconds by default, and the owner can choose the speed and the time.
- High risk: a wrong byte or a late Stop would first show on a moving belt. Extra check: the owner reads through one recorded rehearsal before 2.2.
