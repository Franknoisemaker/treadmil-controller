---
id: 6
type: story
title: "The window has the owner's new design"
parent: epic-control-panel-and-session-log
covers: [R1, R2, R3, R4]
after: [4, "2.9"]
refined: true
hitl: false
risk: high
---

# The window has the owner's new design

## Description

The owner redesigned the window in Google Stitch. This story gives the existing window that look, so that the set speed and Stop are easier to read and hit from the belt. Only the look changes: what the window does, and when, stays as 3.1 to 3.4 built it. It comes before the real workout (3.5), so that the owner tries the final window on the belt only once.

## Requirements

1. **The run looks like the design** (R1)
   **Given** the window open on a simulated treadmill
   **When** a run is connected, started and stopped
   **Then** the window has the design's dark colours, type, spacing and rounded panels, in its order: a header, a wide panel with the set speed, the controls on the left, and the readings with the messages below them on the right
   **And** the header shows whether the treadmill is simulated or real, and the state of the connection
   **And** each button that has a key shows it as in the design

2. **The set speed is the largest reading** (R1)
   **Given** a run
   **When** the treadmill reports its set speed
   **Then** it is the largest text among the readings, in km/h with mph beside it, labelled as the speed that the treadmill is set to
   **And** a bar shows it as a part of the speed cap in force, with that cap at its end
   **And** a speed not known yet is shown as unknown with an empty bar, not as 0

3. **Every reading of today is still there** (R1, R4)
   **Given** any state of the run
   **When** the owner looks at the readings
   **Then** state, waiting speed, elapsed time, total running time and distance each have a panel, with the captions and values that the window has now
   **And** a sixth panel shows the treadmill's own speed unit, or unknown until the treadmill has told it
   **And** old readings, the set speed included, are marked as old and look different from current ones

4. **Stop stays the one that cannot be missed** (R2)
   **Given** the window in any state, at its smallest size too
   **When** the owner looks for Stop
   **Then** it is red, fully visible, enabled and in the same place, with more than three times the area of any other button, and nothing else in the window is a red button
   **And** it acts as the mouse goes down and by Space, as now

5. **The window claims nothing the treadmill has not confirmed** (R2)
   **Given** a run in which Stop was pressed
   **When** the stop is not confirmed yet
   **Then** the window says that it is stopping, and neither its text nor its colours say that the belt is at rest
   **And** after that the window says the same as it does now

6. **What the design does not show has the same look** (R2, R3, R4)
   **Given** the scan, the choice of the treadmill, the typed confirmation, a lost connection, a reconnect, missing data, the button that confirms that the belt stands still, Another treadmill, the workout's CSV and a problem with it
   **When** each of them comes up
   **Then** it uses the same colours, type and panels, and shows everything it shows now, readable in full
   **And** nothing else in the window moves when it comes or goes

7. **The plug warning stands out most** (R2)
   **Given** the yellow SIMULATED mark in the header
   **When** a warning to pull the power plug comes up
   **Then** it is far larger than that mark and cannot be taken for it, is readable in full, and stays in view as long as it does now

8. **The look does not need the internet** (R1)
   **Given** a Mac without internet and without the design's fonts installed
   **When** the owner opens the window
   **Then** it has the design's fonts and icons, which come with the app together with their licences, and nothing is fetched
   **And** if one of them cannot be loaded, the window opens with a font of the Mac, and every button still has its text

9. **It fits the owner's screen and can be read** (R1, R2)
   **Given** the owner's screen of 1600 x 900
   **When** the window is at its smallest size
   **Then** it is at most 1024 wide and 720 high, in two columns, and nothing overlaps or is cut off
   **And** text that matters to a run has a contrast of at least 4.5 to 1, except on a button that cannot be pressed

## Boundaries

- Must not connect to the real treadmill during the build or in any test (epic C2).
- Must not change: what each button and key does, the steps of 0.2 km/h, the speed cap, that only Start starts the belt, how fast Stop is written, closing, errors, the CSV, and the terminal commands.
- Must not weaken the tests of 3.1 to 3.4. Only what they say about sizes, places, colours and the wording of a label may follow the design.
- The script in the design file is a simulation and is not a model for behaviour. Where the file and the window of 3.1 to 3.4 disagree about behaviour or text, the window wins.
- Out: a light theme, a button that clears the messages, a layout of one column, the name PaceDeck, a web page or browser view, new controls.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/epic-control-panel-and-session-log.md, Requirements R1 to R4, Constraints C1 to C4
- design — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/imports/stitch-pacedeck-2027-01-01.html, the page and its `tailwind-config` (colours named `dark-*`, type, spacing, radii)
- story — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/tickets/story-the-owner-does-a-whole-run-from-a-window.md, Requirements 2 to 6 and 10
- story — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/tickets/story-the-owner-connects-the-window-to-the-real-treadmill.md, Requirements
- story — _bmad-output/initiative-treadmill-ble-control/tickets/epic-control-panel-and-session-log/tickets/story-the-owner-sees-a-lost-connection-in-the-window-and-reconnect.md, Requirements

## Notes

- Decision: 2027-01-01 — a story of its own before 3.5 (owner).
- Decision: 2027-01-01 — dark theme only, the window keeps the name Treadmill, and the window's behaviour wins over the design file's script (proposed to the owner, who then asked for the story).
- Decision: 2027-01-01 — the criteria are approved as written, to be built once 2.9 is done (owner).
- Finding: 2027-01-01 — the design file differs from the app in behaviour: Faster starts the belt, steps are 0.5 km/h, the top is 20 km/h, and it says "The belt is at rest" as soon as Stop is pressed. None of that is wanted.
- Decision: 2027-01-01 — the design's Stop is made taller, because in the file it has little more area than Start.
- Decision: 2027-01-01 — Reconnect sits in the header as in the design, always visible, and can be pressed only when it can be now.
- The design's fonts are Wix Madefor Display, Instrument Sans and Spline Sans Mono, and its icons are Material Symbols Outlined. The builder checks their licences before adding them.
- High risk: Stop or a warning that is harder to find matters with someone on the belt. Extra check: before 3.5 the owner does a simulated run in the new window, standing where they will stand on the belt.
