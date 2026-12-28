---
title: "Treadmill BLE Control"
template: prd
label: "Initiative PRD"
version: 1.4.0
status: final
created: "2026-12-01"
updated: "2026-12-27"
sources:
  - docs/prd.md
  - docs/hardware/fs-9f1b07.md
  - docs/hardware/captures/2026-12-27-idle-listen.txt
---

# Treadmill BLE Control

## Table of Contents
- [Problem and users](#problem-and-users): why the vendor app's loss matters, who this is for
- [OKRs](#okrs): speed changes stick, stop is immediate, connection holds
- [Scope and non-goals](#scope-and-non-goals): macOS-only v1; auto-reconnect and installer later; no incline
- [Invariants](#invariants): speed cap, stop always works, no QZ code
- [Shared nouns and seams](#shared-nouns-and-seams): connection, treadmill state, target, limits, session
- [Journeys](#journeys): run a workout, stop now, connection drops
- [Epic map](#epic-map): E01 connect, E02 drive, E03 control panel and log
- [Deferred decisions and risks](#deferred-decisions-and-risks): open questions, risks, the 2026-12-27 decisions, where the tickets are

## Problem and users
Written for the developer building this and the coding agents that help. It builds on the original PRD in [docs/prd.md](../../../docs/prd.md) and on what the real treadmill showed on 2026-12-27, in [docs/hardware/fs-9f1b07.md](../../../docs/hardware/fs-9f1b07.md). Where the two disagree, the hardware record wins.

The treadmill's vendor app is gone, so its owner can no longer change speed remotely. The treadmill has no console, so Bluetooth is the only way to operate it. Kinomap can read speed and distance but cannot control speed, and the official FitShow app cannot start the belt (owner, 2026-12-27). Only this app will be able to move it.

The treadmill is called `FS-9f1b07` in the FitShow app and advertises over Bluetooth as `LJJ-071B9F`. It exposes the standard Bluetooth Fitness Machine Service (FTMS), sends treadmill data on it about once a second, and its feature flags say it accepts a target speed. The FitShow channel the original PRD planned to use sent nothing. This app therefore controls the treadmill over FTMS. That control is not yet proven: no app has been seen changing this belt's speed, so a belt test comes before the rest of the driving work.

This is a desktop app, written from scratch, that talks to the treadmill directly: start, stop, pause and speed, with live telemetry and a session log.

Who it serves: one person, the treadmill's owner, on their own computer. Other treadmill owners are non-users.

## OKRs
**Objective:** Change the treadmill's speed from the Mac, reliably. (Owner's words; the owner judges.)

Key results and bands proposed by John, confirmed by the owner.

| OKR | Measure | Today | Passable | Good | Excellent | How measured, when read | Epics |
|---|---|---|---|---|---|---|---|
| **OKR-1 — Speed changes stick** | Share of speed commands sent while running that the treadmill reports as applied within 5 s | 0% (no app changes speed) | 90% | 99% over 10 workouts | 100% over 30 workouts | Session log compares commanded vs reported speed; read after each workout | E02, E03 |
| **OKR-2 — Stop is immediate** | Time from emergency-stop action to Stop command written | n/a | < 500 ms | < 200 ms | < 100 ms | Timestamps in session log; read after each workout | E02, E03 |
| **OKR-3 — Connection holds** | Workouts of 20+ min with no unplanned disconnect | n/a | 4 of 5 | 9 of 10 | 30 of 30 | Disconnect events in session log; read weekly | E01, E02 |

**Counter-metric:** for OKR-1, a command only counts as applied when reported speed is within 0.1 km/h of the target, so a wrong unit or scale can't pass as success.

## Scope and non-goals
**In now**
- E01–E03: connect, drive the treadmill safely, desktop control panel with CSV session log.
- macOS only (the owner's Intel Mac on Ventura); run from source.
- Manual reconnect after a dropped connection.

**Later**
- Auto-reconnect: comes in if manual reconnect proves disruptive mid-workout.
- Packaged installer: comes in when running from the terminal gets in the way, or someone else uses it.
- Windows and Linux: no trigger set; `bleak` keeps this open.
- Web Bluetooth or phone client, from the original PRD's alternatives: comes in if control from beside the treadmill becomes a goal.

**Never**
- Support for any treadmill other than the owner's `FS-9f1b07`.
- Incline control or telemetry: the treadmill reports an incline range of 0–0 %.

## Invariants
- **INV-1 — Never exceed max speed:** No speed is ever sent above the maximum in Limits, enforced at the single point where bytes are written to the treadmill, whatever the caller asked for.
- **INV-2 — Stop always works:** From any app state, stop is reachable and sends Stop at once, ahead of the start-speed gate and any queued command, within the Passable band of **Stop is immediate (OKR-2)**.
- **INV-3 — retired 2026-12-27:** Was the max-incline cap; the treadmill has no incline. The number is not reused.
- **INV-4 — No QZ code copied:** The treadmill protocol is implemented from the published Bluetooth FTMS specification and documented facts only; no QDomyos-Zwift (GPLv3) source is copied or adapted line by line.

## Shared nouns and seams
Drafted from the original PRD, confirmed by the owner.

| Noun | What it is | Major states | Record held by |
|---|---|---|---|
| **Treadmill** | The `FS-9f1b07` unit (advertises as `LJJ-071B9F`) and its belt | — | The device |
| **Connection** | The single BLE link to the treadmill | disconnected, connecting, connected, lost | App (in memory) |
| **Treadmill state** | What the device reports it is doing | countdown, running, paused, stopped, error, safety-stop | Device; app mirrors it from FTMS notifications (which signals mark each state: OQ-2) |
| **Command** | An FTMS control point write: take control, start, stop, pause, target speed | built, sent, retried, failed | App codec (the only place commands are built) |
| **Target** | Requested speed, clamped to Limits | pending (gated), sent, cancelled | App |
| **Limits** | Max speed the app allows: the device-reported maximum (10.0 km/h) by default; the owner can configure a lower one, never a higher one | — | Device reports the maximum; app config holds the lower cap |
| **Telemetry sample** | Timestamped speed, distance and elapsed time as reported | — | App, written to Session log |
| **Session** | One workout from start to end | running, ended | CSV file on disk |

```mermaid
stateDiagram-v2
    [*] --> countdown: Start sent
    countdown --> running: running reported (gate releases Target)
    countdown --> stopped: Stop / Pause (pending Target cancelled)
    running --> paused: Pause
    paused --> running: Start
    running --> stopped: Stop
    paused --> stopped: Stop
    running --> safety_stop: device safety stop
```
*Treadmill state, moved by E02 and shown by E03. The countdown and the gate are carried over from FitShow behavior; the belt test confirms or removes them (OQ-2, OQ-5).*

**Seams**

| System | What crosses | Owner of the other side |
|---|---|---|
| Treadmill Fitness Machine Service (`1826`) | Commands out on `2ad9`, with its replies; treadmill data in on `2acd`; status in on `2ada` and `2ad3` | Vendor firmware (fixed); protocol published by the Bluetooth SIG |
| macOS Bluetooth via `bleak` | Scan, connect, GATT writes and notifications | Apple / `bleak` maintainers |
| Local filesystem | Session CSV files, config | The owner's Mac |

```mermaid
flowchart LR
    App[Treadmill BLE Control app] -- "FTMS commands" --> BLE[macOS Bluetooth / bleak]
    BLE --> TM[FS-9f1b07 treadmill]
    TM -- "treadmill data / status" --> BLE --> App
    App -- "session CSV, config" --> FS[(Local disk)]
```

## Journeys
Drafted from the original PRD, confirmed by the owner.

- **UJ-1 — Run a workout:** The owner closes any other app using the treadmill's Bluetooth, opens the app, finds and connects to `FS-9f1b07` (E01), starts the belt, waits through the countdown, changes speed while running, pauses or stops (E02), watching live telemetry, and afterwards finds the session's CSV log (E03).
- **UJ-2 — Stop now:** From any state, one action stops the belt immediately, ahead of anything queued (E02, reachable in E03's panel). This needs a live connection; without one, the owner pulls the power plug.
- **UJ-3 — Connection drops:** The app notices the BLE link is gone, says so, and the owner reconnects without restarting the app (E02, shown in E03).

## Epic map
Split confirmed by the owner: the original four epics reshaped into three. Contents revised 2026-12-27; the three epics stand.

### E01 — Connect to the treadmill
Find, connect to and hold a connection to `FS-9f1b07`, and record its real GATT layout, reported limits and raw notifications. It sends no commands. Done when the app connects and prints the treadmill's live raw frames, and the findings are recorded; no console-based capture is needed.

Saved for this epic:
- Project skeleton with `bleak` and `pytest`, a stub entry point, and a README (original Story 1.1).
- Scan, flag `FS-` and `LJJ-` devices, let the user pick by index or name (original Story 1.2).
- Enumerate services and characteristics, auto-select write/notify from the known UUID sets, fall back to config, record the real UUIDs (original Story 1.3).

### E02 — Drive the treadmill
Start, stop, pause and change speed from the app over FTMS, with the speed cap and emergency stop, proven on the real belt. Merges the original Epic 2 (protocol core) and Epic 3 (live control), because the protocol core can't be seen working on its own. Done when a speed set from the app visibly changes the running belt.

**It opens with a rehearsal, then the belt test.** The rehearsal (ticket 2.1) builds the speed cap, Stop and the test sequence against a simulated treadmill, so nothing moves. The belt test (ticket 2.2) then runs that sequence on the real belt: take control, start, set a speed, stop. It answers OQ-2, OQ-5 and the open part of OQ-6, and the rest of the epic waits for it. The owner stands beside the belt with the power plug within reach.

Saved for this epic:
- Pure, dependency-free command encoders and data parser, table-tested against the FTMS specification and captured bytes (replaces original Stories 2.1–2.3, which were FitShow frames).
- Use the FTMS channels: the app's automatic pick today is the silent FitShow pair (`fff2`/`fff1`).
- Start-speed gate (original Story 2.4): hold a target until FTMS data shows the belt running; drop the gate if the belt test shows it isn't needed.
- Clamp enforced where bytes hit the wire (see INV-1); the device accepts 1.0–10.0 km/h in 0.1 steps. Bounded write retries, 3 in the reference.
- Emergency stop bypasses gate and queue; disconnect detected promptly; manual reconnect (original Stories 3.1–3.3).

### E03 — Control panel and session log
A desktop window with the controls and live telemetry, plus a per-session CSV log, so a workout doesn't need the terminal. Done when a full workout runs from the window and leaves a CSV behind.

Saved for this epic:
- Start, Stop, Pause, Speed ± (or numeric entry), in the device's 0.1 km/h steps (original Story 4.1).
- Emergency stop visually distinct and always enabled.
- CSV in a configurable folder; logging failures surfaced but never block control (original Story 4.2).
- Warn that other Bluetooth apps must be closed first.

**First epic: E01 — Connect to the treadmill.** Its connection story has recorded the hardware facts. **Next: E02's rehearsal, then its belt test**, because everything after them depends on FTMS control working.

## Deferred decisions and risks
### Open questions

| OQ | Question | Settled by | Needed by |
|---|---|---|---|
| **OQ-2 — Signals match the belt** (narrowed) | Do the FTMS speed and state signals match the real belt as it starts, runs, pauses and stops, and is there a countdown that drops speed commands? | E02 belt test | E02 parser and start-speed gate |
| **OQ-5 — FTMS control works** (new) | Does the belt obey start, target speed and stop sent to `2ad9`? | E02 belt test | The rest of E02, and E03 |
| **OQ-6 — Lost connection** (narrowed) | What does the belt do when Bluetooth drops? The physical stop is answered: the owner pulls the power plug | E02 belt test | E02 reconnect, and the first workout |

Answered on 2026-12-27, from [docs/hardware/fs-9f1b07.md](../../../docs/hardware/fs-9f1b07.md):

| OQ | Answer |
|---|---|
| **OQ-1 — Real UUIDs** | Service `1826`, commands on `2ad9`, treadmill data on `2acd` |
| **OQ-3 — Incline scale** | Does not apply: no incline |
| **OQ-4 — Real limits** | 1.0–10.0 km/h in 0.1 steps, as reported by the device; to be confirmed when the belt moves |
| **OQ-6 — Physical stop** (first part) | The power plug, from the owner. It cannot be tried before the app first moves the belt, because nothing else can start it; how the belt test first proves it is settled when 2.2 is refined |

### Risks

- **FTMS control is ignored (E02, the epic the owner is least sure of):** the device says it accepts a target speed, but Kinomap, an FTMS app, could not change it. The belt test finds out before anything is built on top. If it fails, stop and bring the control path back to the owner; do not keep patching software or switch to FitShow commands unasked.
- **No stop without a connection:** there is no console, so if Bluetooth drops while the belt is moving, the app cannot stop it. The physical stop is the power plug. The belt test runs only with the plug within reach and the owner beside the belt, not on it. Whether the plug can be reached while running on the belt is settled in E02 before the first workout.

### Decisions

All made by the owner on 2026-12-27, after the connection story's hardware findings.

| Decision | Why | Changes |
|---|---|---|
| Control the treadmill over FTMS instead of the FitShow protocol, proving it first with a belt test | FTMS is present and sending data; the FitShow channel is silent | Problem, nouns, seams, INV-4, E02 |
| Drop incline entirely | The device reports a 0–0 % range and no incline target | INV-3 retired, OKR-1, scope, E02, E03; original FR6 and FR8 now cover speed only |
| Cap speed at the device's 10.0 km/h; the owner can set it lower, never higher | It is the device's own reported maximum | Limits, INV-1, OQ-4 answered |
| Keep the start-speed gate until the belt test, detecting running from FTMS data | The countdown quirk is known from FitShow and unseen on this unit | E02, OQ-2 |
| Narrow OQ-2 to checking FTMS signals against the moving belt; close OQ-3 and OQ-4 | The FTMS layout is published, but only an idle belt has been captured | Open questions |
| Put the first command to the belt at the start of E02; E01 sends none | The remaining E01 spike needed a console that does not exist | E01, E02 |
| Rehearse on a simulated treadmill (2.1) before the belt test (2.2) | The belt test needs the speed cap and Stop already in place | E02 |
| The physical stop is the power plug | There is no console, and the app cannot stop the belt without a connection | OQ-6, risks, E02 |
| The plug is not tried before the belt test | The FitShow app cannot start the belt, so only this app can move it | OQ-6, E02 C5 |

These replace the original PRD's claim that the module lacks the FTMS control point `2ad9`, and its Appendix A as the protocol reference.

### Tickets

The tickets were replanned on 2026-12-27 to match this document. The breakdown starts at the [initiative ticket](../initiative-treadmill-ble-control.md); the next work is in [E02 — Drive the treadmill](../tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md).
