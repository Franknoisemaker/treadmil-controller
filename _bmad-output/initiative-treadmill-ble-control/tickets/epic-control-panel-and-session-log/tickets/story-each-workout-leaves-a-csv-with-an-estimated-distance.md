---
id: 3
type: story
title: "Each workout leaves a CSV with an estimated distance"
parent: epic-control-panel-and-session-log
covers: [R5, R6]
after: [2]
refined: true
hitl: false
risk: medium
---

# Each workout leaves a CSV with an estimated distance

## Description

A workout is everything from the first start until the window is closed, breaks included. It leaves one CSV, from which the three goals can be read. The treadmill always reports a distance of 0, so the app estimates it, and the owner can correct the estimate after measuring.

## Requirements

1. **One workout, one CSV** (R5)
   **Given** a workout of two runs with a break between them
   **When** the owner closes the window
   **Then** there is one CSV for it, in which every row carries its time and run number
   **And** a window closed without any start leaves no CSV
   **And** a simulated workout can be told from a real one by the file's name and by its rows

2. **The CSV holds the workout** (R5)
   **Given** a run in progress
   **When** readings, commands, states and messages come in
   **Then** the CSV has a row for each reading (set speed, elapsed time, estimated distance, state), each command and its result, each Stop, each change of state and each disconnect
   **And** its columns are the same in every file, with their units in the names, and are explained in the README
   **And** it opens in Numbers and Excel as a table without any conversion

3. **The goals can be read from the CSV alone** (R5; OKR-1, OKR-2, OKR-3)
   **Given** the CSV of any workout
   **When** someone reads only that file
   **Then** it tells for each speed sent while running whether the treadmill reported it as set within 5 seconds and within 0.1 km/h
   **And** the milliseconds from each Stop action to its write
   **And** how long the workout lasted, and whether the connection was lost without the owner asking for it

4. **The owner sees the result** (R5)
   **Given** a workout in the window
   **When** a run ends
   **Then** the window shows the path of the CSV and the workout's three results so far, and its total running time and distance

5. **The folder can be chosen** (R5)
   **Given** the config file
   **When** the owner sets a folder for workouts
   **Then** the CSVs go there, and it is created if missing
   **And** without the setting they go to a default folder that git ignores

6. **A crash keeps what was logged** (R5)
   **Given** a run in progress
   **When** the app is killed
   **Then** the CSV holds everything up to at most 2 seconds before, and can still be opened

7. **Logging never gets in the way** (R5)
   **Given** a folder that cannot be created or written, or a disk that is full or very slow, before or during a run
   **When** the owner starts, changes speed or stops
   **Then** each works as fast as with a healthy disk, Stop within 500 ms
   **And** the window says that the log is missing or incomplete, and goes on showing it
   **And** this holds for the run's own recording too when the window is used

8. **Distance is estimated** (R6)
   **Given** a simulated run at a steady set speed
   **When** it has run for 10 minutes of treadmill time
   **Then** the distance is the set speed times the running time, to within 1%, also when the speed changed on the way
   **And** the countdown, the time after Stop was accepted, and gaps of more than 3 seconds without readings add nothing
   **And** it is labelled as an estimate in the window and in the CSV

9. **The estimate can be corrected later** (R6)
   **Given** the config file
   **When** the owner sets a correction factor from 0.5 to 2.0, such as 1.05
   **Then** the estimated distance is multiplied by it, in the window and in the CSV, and the CSV holds the factor used
   **And** the owner can also choose the treadmill's own distance, or none, instead of the estimate
   **And** without these settings the estimate is used with a factor of 1
   **And** the correction never changes a speed that is sent or shown

10. **A wrong setting is explained** (R5, R6)
    **Given** a config with a misspelled or impossible setting for the folder or the distance
    **When** the owner opens the window
    **Then** the app names the setting and what is allowed, before it connects

## Boundaries

- Must not connect to the real treadmill during the build or in any test.
- Must not change: the recordings of the belt tests and the terminal run and their format, and what the terminal run shows.
- Out: CSVs from the terminal commands, a report over several workouts, charts, export to other apps, calories.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/epic-control-panel-and-session-log.md, Requirements R5 and R6
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, OKRs
- story — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/story-the-owner-controls-a-whole-run-from-the-terminal.md, Acceptance criterion 11
- hardware — docs/hardware/fs-9f1b07.md, Belt test over FitShow (distance stayed 0; the set speed is not the belt's)
- prd — docs/prd.md, Story 4.2

## Notes

- Decision: 2026-12-31 — approved for unattended building, at the owner's request.
- Decision: 2026-12-31 — one CSV per workout; the distance is an estimate that can be corrected in the config after the final real test (owner).
- Assumption: a workout lasts from the first start until the window is closed.
- Assumption: the correction applies to later workouts. Older CSVs are not rewritten; they hold the set speed, times and factor, so their distance can be worked out again.
