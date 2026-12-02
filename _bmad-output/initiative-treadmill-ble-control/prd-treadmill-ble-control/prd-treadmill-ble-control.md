---
title: "Treadmill BLE Control"
template: prd
label: "Initiative PRD"
version: 1.4.0
status: final
created: "2026-12-01"
updated: "2026-12-01"
sources:
  - docs/prd.md
---

# Treadmill BLE Control

## Table of Contents
- [Problem and users](#problem-and-users): why the vendor app's loss matters, who this is for
- [OKRs](#okrs): speed changes stick, stop is immediate, connection holds
- [Scope and non-goals](#scope-and-non-goals): macOS-only v1; auto-reconnect and installer later
- [Invariants](#invariants): speed and incline caps, stop always works, no QZ code
- [Shared nouns and seams](#shared-nouns-and-seams): connection, treadmill state, target, limits, session
- [Journeys](#journeys): run a workout, stop now, connection drops
- [Epic map](#epic-map): E01 connect, E02 drive, E03 control panel and log
- [Deferred decisions and risks](#deferred-decisions-and-risks): the four hardware questions, the firmware-lockout risk

## Problem and users
Written for the developer building this and the coding agents that help, building on the original PRD in [docs/prd.md](../../../docs/prd.md) (its Appendix A holds the FitShow protocol reference).

The treadmill's vendor app is gone, so its owner can no longer change speed or incline remotely. The treadmill's FitShow BLE module (`FS-9f1b07`) speaks a proprietary UART-over-BLE protocol, not standard FTMS control: Kinomap can read speed and distance but cannot control speed, and the official FitShow app starts the belt but speed changes don't stick. The likely cause is a firmware quirk (speed commands sent during the start countdown are acknowledged and dropped), which makes a custom app that waits for RUNNING feasible.

This is a desktop app, written from scratch, that talks to the treadmill directly: start, stop, pause, speed and incline, with live telemetry and a session log.

Who it serves: one person, the treadmill's owner, on their own computer. Other FitShow treadmill owners are non-users.

## OKRs
**Objective:** Change the treadmill's speed from the Mac, reliably. (Owner's words; the owner judges.)

Key results and bands proposed by John, confirmed by the owner.

| OKR | Measure | Today | Passable | Good | Excellent | How measured, when read | Epics |
|---|---|---|---|---|---|---|---|
| **OKR-1 — Speed changes stick** | Share of speed/incline commands sent while RUNNING that the treadmill reports as applied within 5 s | 0% (no app changes speed) | 90% | 99% over 10 workouts | 100% over 30 workouts | Session log compares commanded vs reported speed; read after each workout | E02, E03 |
| **OKR-2 — Stop is immediate** | Time from emergency-stop action to Stop frame written | n/a | < 500 ms | < 200 ms | < 100 ms | Timestamps in session log; read after each workout | E02, E03 |
| **OKR-3 — Connection holds** | Workouts of 20+ min with no unplanned disconnect | n/a | 4 of 5 | 9 of 10 | 30 of 30 | Disconnect events in session log; read weekly | E01, E02 |

**Counter-metric:** for OKR-1, a command only counts as applied when reported speed is within 0.1 of the target, so a wrong unit (km/h vs mph) or scale can't pass as success.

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

## Invariants
- **INV-1 — Never exceed max speed:** No speed is ever sent above the configured maximum, enforced at the single point where bytes are written to the treadmill, whatever the caller asked for.
- **INV-2 — Stop always works:** From any app state, stop is reachable and sends Stop at once, ahead of the start-speed gate and any queued command, within the Passable band of **Stop is immediate (OKR-2)**.
- **INV-3 — Never exceed max incline:** No incline is ever sent above the configured maximum, enforced at the same single write point as INV-1.
- **INV-4 — No QZ code copied:** The FitShow protocol is reimplemented from documented facts only (the original PRD's Appendix A); no QDomyos-Zwift (GPLv3) source is copied or adapted line by line.

## Shared nouns and seams
Drafted from the original PRD, confirmed by the owner.

| Noun | What it is | Major states | Record held by |
|---|---|---|---|
| **Treadmill** | The `FS-9f1b07` FitShow module and belt | — | The device |
| **Connection** | The single BLE link to the treadmill | disconnected, connecting, connected, lost | App (in memory) |
| **Treadmill state** | What the device reports it is doing | countdown, running, paused, stopped, error, safety-stop | Device; app mirrors it from status frames |
| **Command** | A FitShow frame sent to the device: start, stop, pause, target | built, sent, retried, failed | App codec (the only place frames are built) |
| **Target** | Requested speed and incline, clamped to Limits | pending (gated), sent, cancelled | App |
| **Limits** | Max speed and incline the app allows | — | App config, seeded from device info (OQ-4) |
| **Telemetry sample** | Timestamped speed, incline, distance as reported | — | App, written to Session log |
| **Session** | One workout from start to end | running, ended | CSV file on disk |

```mermaid
stateDiagram-v2
    [*] --> countdown: Start sent
    countdown --> running: status RUNNING (gate releases Target)
    countdown --> stopped: Stop / Pause (pending Target cancelled)
    running --> paused: Pause
    paused --> running: Start
    running --> stopped: Stop
    paused --> stopped: Stop
    running --> safety_stop: device safety stop
```
*Treadmill state, moved by E02 and shown by E03.*

**Seams**

| System | What crosses | Owner of the other side |
|---|---|---|
| Treadmill FitShow BLE module | Commands out; status, info and data frames in | Vendor firmware (fixed, undocumented) |
| macOS Bluetooth via `bleak` | Scan, connect, GATT writes and notifications | Apple / `bleak` maintainers |
| Local filesystem | Session CSV files, config | The owner's Mac |

```mermaid
flowchart LR
    App[Treadmill BLE Control app] -- "FitShow commands" --> BLE[macOS Bluetooth / bleak]
    BLE --> TM[FS-9f1b07 treadmill]
    TM -- "status / info / data frames" --> BLE --> App
    App -- "session CSV, config" --> FS[(Local disk)]
```

## Journeys
Drafted from the original PRD, confirmed by the owner.

- **UJ-1 — Run a workout:** The owner closes any other app using the treadmill's Bluetooth, opens the app, finds and connects to `FS-9f1b07` (E01), starts the belt, waits through the countdown, changes speed and incline while running, pauses or stops (E02), watching live telemetry, and afterwards finds the session's CSV log (E03).
- **UJ-2 — Stop now:** From any state, one action stops the belt immediately, ahead of anything queued (E02, reachable in E03's panel).
- **UJ-3 — Connection drops:** The app notices the BLE link is gone, says so, and the owner reconnects without restarting the app (E02, shown in E03).

## Epic map
Split confirmed by the owner: the original four epics reshaped into three.

### E01 — Connect to the treadmill
Find, connect to and hold a connection to `FS-9f1b07`, log its real GATT layout and raw notifications, and answer the hardware questions the protocol work depends on. Done when the app connects and prints the treadmill's live raw frames.

Saved for this epic:
- Project skeleton with `bleak` and `pytest`, a stub entry point, and a README (original Story 1.1).
- Scan, flag `FS-` devices, let the user pick by index or name (original Story 1.2).
- Enumerate services and characteristics, auto-select write/notify from the known UUID sets, fall back to config, record the real UUIDs (original Story 1.3).

### E02 — Drive the treadmill
Start, stop, pause and change speed and incline from the app, with the start-speed gate, safety clamps and emergency stop, proven on the real belt. Merges the original Epic 2 (protocol core) and Epic 3 (live control), because the protocol core can't be seen working on its own. Done when a set speed visibly changes the belt after RUNNING.

Saved for this epic:
- Pure, dependency-free frame codec and command encoders, table-tested against Appendix A bytes (original Stories 2.1–2.2).
- Notification parser mapping status codes to named states (original Story 2.3).
- Start-speed gate API and semantics (original Story 2.4).
- Clamp enforced where bytes hit the wire (see INV-1, INV-3); bounded write retries, 3 in the reference.
- Emergency stop bypasses gate and queue; disconnect detected promptly; manual reconnect (original Stories 3.1–3.3).

### E03 — Control panel and session log
A desktop window with the controls and live telemetry, plus a per-session CSV log, so a workout doesn't need the terminal. Done when a full workout runs from the window and leaves a CSV behind.

Saved for this epic:
- Start, Stop, Pause, Speed ±, Incline ± (or numeric entry), step sizes confirmed on the device (original Story 4.1).
- Emergency stop visually distinct and always enabled.
- CSV in a configurable folder; logging failures surfaced but never block control (original Story 4.2).
- Warn that other Bluetooth apps must be closed first.

**First epic: E01 — Connect to the treadmill.** It answers the hardware questions (OQ-1 to OQ-4) that E02's device-specific work waits on. E02 starts its hardware-independent parts in parallel.

## Deferred decisions and risks
**Risk — speed commands still ignored (E02, the epic the owner is least sure of):** if, with the start-speed gate implemented correctly, the belt still ignores speed commands, treat it as a hardware or firmware lockout and stop patching software (from the original PRD). E01 lowers this risk early by capturing real traffic.

Hardware questions (original PRD, Appendix A): E01 answers them on the real treadmill and records them in the project. E02 starts in parallel on what is already known (frame format, checksum, start-speed gate); only device-specific encoding and parsing waits for the answers.

| OQ | Question | Settled by | Needed by |
|---|---|---|---|
| **OQ-1 — Real UUIDs** | Which service, write and notify characteristics `FS-9f1b07` exposes | E01 | E02 wiring to the device |
| **OQ-2 — Frame layout** | Byte layout of INFO (`0x50`) and DATA (`0x52`) frames: speed, incline, distance offsets | E01 (captures traffic) | E02 parser |
| **OQ-3 — Incline scale** | Plain 1:1 incline, or ×2 ("noblepro" variant) | E01 | E02 target encoder |
| **OQ-4 — Real limits** | Max speed and incline from the device's INFO frame, to set the clamp | E01 | E02 clamp |
