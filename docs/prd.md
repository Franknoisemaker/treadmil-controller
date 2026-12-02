# Treadmill BLE Control App Product Requirements Document (PRD)

## Goals and Background Context

### Goals

- Restore full remote control (start, stop, pause, and — critically — speed/incline adjustment) of the user's treadmill after the original vendor app became unavailable.
- Build a custom application that talks directly to the treadmill's existing Bluetooth LE module, with no dependency on any third-party vendor app.
- Collect and display live workout telemetry (speed, distance, incline/elapsion time) during a session.
- Ship something runnable quickly (single developer, side project) while leaving room to add a proper UI, data logging/export, and packaging later.
- Avoid any approach that could trigger the treadmill's internal safety lockouts or create a physically unsafe control path (no uncapped speed writes, always a reachable stop).

### Background Context

The treadmill has a built-in Bluetooth LE module that advertises as **`FS-9f1b07`**. The `FS-` prefix identifies it as a **FitShow** white-label BLE module, a very common OEM component used across many budget/mid-range "smart" treadmills.

The user's original control app is no longer available. Two replacement paths were evaluated and ruled out or constrained:

1. **Generic fitness apps (Kinomap, Zwift, etc.)** — these apps target the open **FTMS** (Fitness Machine Service, BLE SIG standard, service `0x1826`) protocol. Kinomap successfully *reads* speed/distance from the treadmill (likely via FTMS-shaped parsing or a compatibility shim), but **cannot control speed**, because FitShow modules do not implement the standard FTMS write characteristic (`0x2AD9`) — they use a proprietary UART-over-BLE command set instead.
2. **The official FitShow app** — can start the treadmill but, in the user's testing, does not reliably let them increase/decrease speed either.

Investigation of a mature open-source project that already supports FitShow hardware (**QDomyos-Zwift / "QZ"**, GPLv3, `github.com/cagnulein/qdomyos-zwift`) surfaced the likely root cause and the full wire protocol (see **Appendix A**). Critically, the QZ source contains an explicit, tested workaround for a FitShow firmware quirk: **a target-speed/incline command sent while the treadmill is still in its start countdown is acknowledged by the device but silently ignored** — the command only takes effect once the treadmill's own status notification reports a true `RUNNING` state. This strongly suggests the user's experience with the official FitShow app is a timing/UX issue in that app, not a hardware safety lockout — which is good news for this project's feasibility.

This PRD defines a custom application, built from scratch by the user (not a fork of QZ), that reimplements only the protocol knowledge needed: BLE discovery, the FitShow frame format, the command set, and the start/running gating behavior — plus a minimal control UI and telemetry logging.

**License note:** QZ is GPLv3-licensed. This project must not copy QZ source code verbatim. The facts captured here (UUID ranges, frame format, command byte values, state-machine behavior) are protocol/interoperability information, not creative expression, and are being reimplemented independently in a different language/stack. If any QZ code is directly reused or adapted line-by-line in the future, the resulting project would need to comply with GPLv3 (including making its own source available). Keep this in mind when scaffolding the repo (pick a license consciously).

### Changelog

| Date       | Version | Description                                               | Author |
|------------|---------|-------------------------------------------------------------|--------|
| 2026-11-28 | 0.1     | Initial PRD drafted from prior research (Gemini sessions + QZ source analysis) | Claude (Cowork), for Paco |

## Requirements

### Functional

- **FR1:** The app shall scan for nearby BLE devices and identify the target treadmill by its advertised name prefix (`FS-...`), allowing the user to confirm/select the correct device if more than one is found.
- **FR2:** The app shall connect to the treadmill over BLE and discover its GATT services/characteristics, auto-detecting which UUID variant the module exposes (service `0xfff0`/`0xffe0`/custom `...ae00` family; write characteristic `0xffe1`/`0xfff2`/`0xae01`; notify characteristic `0xffe4`/`0xfff1`/`0xae02`), since the exact IDs can differ by module batch.
- **FR3:** The app shall subscribe to the notify characteristic and parse incoming FitShow frames (see Appendix A frame format) into structured events: status updates (start countdown with remaining seconds, running, stopped, paused, error, safety-stop) and data updates (current speed, incline, distance/other sport data).
- **FR4:** The app shall be able to encode and send a **Start** command, including the sport-id/mode fields.
- **FR5:** The app shall be able to encode and send a **Stop** command and a **Pause** command (distinct codes), and shall correctly fall back from Pause to Stop where the device state machine requires it (see Appendix A, `fitshowStopCommand` behavior).
- **FR6:** The app shall be able to encode and send a **Target speed/incline** command with a user-specified speed (converted to the device's internal mph×10 unit) and incline.
- **FR7:** The app shall implement a "start-speed gate": any pending Target command issued around a Start action must be held and only sent after the device's status notification confirms `RUNNING` — it must not be sent (or must be resent) while the device is still in the start countdown, mirroring the confirmed FitShow firmware quirk.
- **FR8:** The app shall enforce a configurable maximum speed and maximum incline, rejecting or clamping any command that would exceed them, regardless of what the UI requests.
- **FR9:** The app shall provide an always-reachable "Emergency Stop" action that sends the Stop command immediately, bypassing the start-speed gate and any other queued command.
- **FR10:** The app shall display live telemetry (current speed, incline, distance, elapsed time, connection status) updated as notifications arrive.
- **FR11:** The app shall detect BLE disconnects and reflect connection state in the UI; reconnection is a manual user action in v1 (auto-reconnect is a stretch goal, not required for MVP).
- **FR12:** The app shall log each session's telemetry (timestamped speed/incline samples) to a local file for later review (format: CSV at minimum).
- **FR13:** The app shall expose simple user controls: Start, Stop, Pause, Speed+/Speed-, Incline+/Incline- (or direct numeric entry), sized to the device's real step granularity (FitShow commonly uses 0.1 units for speed, and a 0.5/1.0 step for incline to avoid continuous beeping — confirm exact granularity during device testing).

### Non-Functional

- **NFR1:** The app must run on the user's primary development machine OS (confirm target OS — see Technical Assumptions) without requiring the user's phone, so it is independent of any mobile vendor app.
- **NFR2:** BLE communication must handle intermittent packet loss/timeouts gracefully: unacknowledged writes should be retried a bounded number of times (reference implementation retries 3 times before surfacing a warning) rather than hanging indefinitely.
- **NFR3:** The app must never allow a write path that can set speed outside the clamped min/max range defined in FR8, even if a bug elsewhere in the code computes an out-of-range value — the clamp must be enforced at the single point where bytes are serialized onto the wire.
- **NFR4:** The app must treat the FitShow link as single-consumer: it must document (and the UI must warn) that any other app using the treadmill's Bluetooth (e.g. Kinomap, the official FitShow app) must be fully closed before this app connects, since the module only supports one active BLE connection.
- **NFR5:** Telemetry logging must not block or slow down the command path — speed changes and emergency stop must remain responsive even while writing log data.
- **NFR6:** Code that encodes/decodes the FitShow frame format should be isolated in its own module/package, independent of UI and BLE transport specifics, so it can be unit-tested without real hardware (using the known-good frame examples in Appendix A as test fixtures).

## Technical Assumptions

### Repository Structure: Single Repo

A single repository is sufficient for this project's scope (one application, optional small companion scripts for protocol exploration/testing).

### Service Architecture: Modular Monolith (single process)

A single local application process, structured into clearly separated modules: BLE transport, FitShow protocol codec, application/state logic (including the start-speed gate), telemetry logging, and UI. No backend/server component is required — all control happens over a direct local BLE connection between the app and the treadmill.

### Recommended Stack

Primary recommendation, carried over from prior research in this project:

- **Language/runtime:** Python 3.11+
- **BLE library:** `bleak` (cross-platform BLE library for Python; confirmed as the best fit for rapid prototyping and for isolating the protocol codec from the transport).
- **UI:** start with a minimal CLI or `CustomTkinter`/`PyQt` desktop UI for MVP; a richer UI is an explicit stretch goal, not part of MVP.
- **Why Python/Bleak over the alternatives already discussed:** fastest path to a working prototype against real hardware, best fit for also handling telemetry analysis later, cross-platform (Windows/Mac/Linux) without the Web Bluetooth's iOS/Safari limitation.

Alternatives considered (documented for completeness, not selected for MVP):

- **Web Bluetooth API (browser/PWA):** zero install, but blocked on Safari/iOS; viable later as a lightweight secondary client if cross-device access (e.g. phone/tablet beside the treadmill) becomes a goal.
- **Node.js + `@abandonware/noble` (Electron/Tauri):** viable if the user prefers a JS/TS stack and wants a polished packaged desktop app; same protocol logic applies, just a different transport library.

### Testing Requirements

Unit + Integration. Unit-test the FitShow frame encoder/decoder and the start-speed gate state machine with no hardware required (table-driven tests against the byte sequences in Appendix A). Integration-test the BLE transport and full command flow against the real treadmill, since no FitShow hardware simulator is assumed to exist.

### Additional Technical Assumptions and Requests

- Confirm the exact write/notify UUIDs and frame details against the user's specific `FS-9f1b07` module before finalizing the codec (Epic 1, Story 1.2) — the values in Appendix A are reference values pulled from a multi-device open-source project and may need small per-unit adjustments (e.g. mph vs km/h base unit, incline scale factor for "noblepro" variants).
- Treat the treadmill's physical safety behavior as authoritative: if, after implementing the RUNNING-gate correctly, speed commands still don't take effect, stop and treat it as a hardware/firmware lockout rather than continuing to patch the software.
- Keep the protocol codec dependency-free (pure Python, no BLE imports) so it can be reused unchanged if the transport layer is swapped later (e.g. moving to Node/Electron for packaging).

## Epic List

- **Epic 1: Foundation & BLE Connectivity** — Set up the project, connect to the treadmill over BLE, and reliably identify its exact characteristic layout, producing a runnable script that can open and hold a connection.
- **Epic 2: FitShow Protocol Core** — Implement the frame codec, the full command set (start/stop/pause/target), the status/data notification parser, and the start-speed gate — fully unit-tested, independent of hardware.
- **Epic 3: Live Control & Telemetry** — Wire the protocol core to the real BLE transport to drive the treadmill end-to-end (start, change speed/incline, stop/pause, emergency stop) and surface live telemetry.
- **Epic 4: Minimal Control UI & Session Logging** — Add a basic desktop UI for the controls/telemetry in Epic 3, plus CSV session logging, so the app is usable without reading console output.

### Epic 1: Foundation & BLE Connectivity

**Goal:** Stand up the project skeleton and prove the computer can reliably find, connect to, and stay connected to the `FS-9f1b07` treadmill over BLE, and that we know exactly which GATT characteristics it exposes — the prerequisite for everything else.

#### Story 1.1 Project scaffolding

As a developer, I want a runnable Python project skeleton with dependencies declared, so that I have a consistent place to build the app.

Acceptance Criteria:
1: A git repository exists with a `pyproject.toml`/`requirements.txt` declaring `bleak` (and a test runner, e.g. `pytest`).
2: Running the project's entry point (even a stub) executes without error on the developer's machine.
3: A `README.md` explains how to install dependencies and run the app.

#### Story 1.2 BLE scan and device identification

As a user, I want the app to scan for nearby BLE devices and find my treadmill by its `FS-` name prefix, so that I don't have to hardcode a MAC address that could change.

Acceptance Criteria:
1: Running the scan command lists nearby BLE devices with name and address.
2: Devices whose advertised name starts with `FS-` are flagged/highlighted as likely matches.
3: The user can select a specific device (by index or by exact name) to proceed to connection, even if multiple `FS-` devices are found.

#### Story 1.3 Connect and discover GATT layout

As a developer, I want the app to connect to the selected device and enumerate its services/characteristics, so that I can confirm which UUID variant this specific module uses before writing the protocol codec.

Acceptance Criteria:
1: On connect, the app logs every discovered service UUID and, for each, every characteristic UUID with its properties (read/write/notify/write-without-response).
2: The app automatically selects the write characteristic (one of `0xffe1`/`0xfff2`/`0xae01` or equivalent) and the notify characteristic (one of `0xffe4`/`0xfff1`/`0xae02` or equivalent) based on discovered properties, falling back to explicit configuration if auto-detection is ambiguous.
3: The app subscribes to notifications on the notify characteristic and logs raw incoming bytes (no parsing yet), confirming the treadmill is actively sending data.
4: A documented note (code comment or doc update) records the exact UUIDs found on the user's real hardware, for use in Epic 2.

### Epic 2: FitShow Protocol Core

**Goal:** Implement a fully unit-tested, hardware-independent module that encodes FitShow commands and decodes FitShow notifications, including the start-speed gate state machine — so the logic is correct before it ever touches the real treadmill.

#### Story 2.1 Frame codec (encode/decode with checksum)

As a developer, I want a pure-function encoder/decoder for the FitShow frame format, so that the rest of the app never has to deal with raw byte-twiddling.

Acceptance Criteria:
1: `encode_frame(payload: bytes) -> bytes` prepends `0x02`, appends the XOR checksum of the payload bytes, then appends `0x03`, matching the reference example `payload=[0x53, 0x03]` → `02 53 03 50 03`.
2: `decode_frame(raw: bytes) -> bytes | None` validates header/footer and checksum, returning the inner payload on success and `None` (or raising a specific exception) on a malformed/corrupt frame.
3: Unit tests cover at least: a valid single-byte-payload frame, a valid multi-byte payload frame, a frame with a corrupted checksum (rejected), and a frame with missing header/footer (rejected).

#### Story 2.2 Command encoders

As a developer, I want typed functions for each FitShow command, so that calling code can't construct an invalid command by hand.

Acceptance Criteria:
1: `build_start_command(sport_id=0, mode=0) -> bytes` returns the encoded frame for payload `[0x53, 0x01, sport_id(4 bytes LE), mode, 0x00, 0x00, 0x00]`.
2: `build_stop_command(pause: bool, merach_t12_variant: bool = False) -> bytes` returns the encoded frame for payload `[0x53, code]`, where `code` is `0x03` for Stop, `0x06` for Pause on standard variants, and `0x0a` for Pause on the `merach_t12` variant — matching the reference behavior.
3: `build_target_command(speed_kmh: float, incline: float, unit="km/h") -> bytes` converts speed to the device's internal mph×10 scale, clamps to the configured min/max (FR8), and returns the encoded frame for payload `[0x53, 0x02, speed_byte, incline_byte]`.
4: Unit tests cover unit conversion correctness (km/h ↔ mph), clamping at both ends, and exact byte output for at least one known-good example of each command.

#### Story 2.3 Notification parser

As a developer, I want incoming frames decoded into typed status/data events, so the app logic never parses raw bytes outside this module.

Acceptance Criteria:
1: A `parse_notification(frame_payload: bytes) -> Event` function distinguishes status frames (command byte `0x51`) from data/info frames, returning a structured event (e.g. `StatusEvent(state, countdown_seconds)` or `DataEvent(speed, incline, distance, ...)`).
2: Status values are mapped to named states: start-countdown, running, stopped, paused, error, safety-stop (per Appendix A status codes), not left as raw integers in calling code.
3: Unit tests cover at least one example of each recognized status and a representative data frame.

#### Story 2.4 Start-speed gate

As a developer, I want a small state machine that withholds target-speed/incline commands until the treadmill reports `RUNNING`, so the app never relies on a command that the firmware silently drops.

Acceptance Criteria:
1: The gate exposes `start_sent()`, `running_confirmed()`, `cancel(reason)`, and `can_send_target(start_requested, stop_requested) -> bool`, matching the reference semantics (no target may be sent while waiting for RUNNING, or while a start/stop is in flight).
2: If a Stop/Pause/End status arrives while the gate is waiting for RUNNING, the pending target is cancelled rather than sent late.
3: Unit tests cover: target blocked during countdown, target released exactly once RUNNING is confirmed, and target cancelled if a stop arrives before RUNNING.

### Epic 3: Live Control & Telemetry

**Goal:** Connect the Epic 2 protocol core to the Epic 1 BLE transport and drive the real treadmill end-to-end, confirming on actual hardware that speed/incline control now works.

#### Story 3.1 Wire protocol core to BLE transport

As a developer, I want the app to use the Epic 2 encoders/decoders over the Epic 1 BLE connection, so that commands sent from the app actually reach the treadmill and responses are parsed, not just logged as raw bytes.

Acceptance Criteria:
1: Writes to the treadmill use the encoders from Story 2.2 (no ad-hoc byte arrays elsewhere in the app).
2: Incoming notifications are run through the Story 2.3 parser and exposed as app-level events (not raw bytes) to any listener (UI, logger).
3: A manual test log (in the PR/commit, or a short doc note) records: connect → start → wait for RUNNING → set speed to a specific value → observed actual belt speed change, confirming the full loop works against the physical `FS-9f1b07` unit.

#### Story 3.2 Full control actions

As a user, I want to start, stop, pause, change speed, and change incline from the app, so that I have complete remote control of the treadmill.

Acceptance Criteria:
1: Each control action (start/stop/pause/speed change/incline change) is available as a single app-level call/command, internally respecting the start-speed gate (Story 2.4) without the caller needing to know about it.
2: Repeated/out-of-order calls (e.g. speed change while already stopped, stop while still counting down) do not crash the app and behave sensibly (e.g. a stop always cancels a pending start-gated target, per FR9).
3: Clamping from FR8/NFR3 is verified to apply even when called through this full path, not just at the unit-test level from Story 2.2.

#### Story 3.3 Emergency stop and disconnect handling

As a user, I want an emergency stop that always works and a clear indication when the connection drops, so that I never lose the ability to stop the belt.

Acceptance Criteria:
1: An emergency-stop action is reachable from any app state and bypasses the start-speed gate and any queued commands, sending Stop immediately.
2: If the BLE connection drops unexpectedly, the app detects it (not just on the next failed write) and clearly reports "disconnected" rather than silently hanging.
3: After a disconnect, the user can manually trigger a reconnect attempt without restarting the whole app.

### Epic 4: Minimal Control UI & Session Logging

**Goal:** Make the app usable day-to-day without reading logs/terminal output, and keep a record of workouts.

#### Story 4.1 Basic control UI

As a user, I want a simple window with Start/Stop/Pause, speed +/-, incline +/-, and live telemetry, so I can control my workout without the command line.

Acceptance Criteria:
1: The UI exposes all FR13 controls and updates telemetry (speed/incline/distance/elapsed time) in near-real-time as events arrive from Epic 3.
2: The UI visibly reflects connection state (connected/disconnected/reconnecting) and the current treadmill state (countdown/running/stopped/paused).
3: The emergency-stop control is visually distinct and always enabled, independent of other UI state.

#### Story 4.2 Session logging

As a user, I want each workout's telemetry saved to a file, so that I can review past sessions.

Acceptance Criteria:
1: While a session is running, timestamped samples (speed, incline, distance) are appended to a per-session CSV file in a configurable local folder.
2: Logging failures (e.g. disk full, permission error) are surfaced to the user but do not interrupt treadmill control (NFR5).
3: A finished session's log file path is shown to the user (e.g. in the UI or a final console message) so they can find it.

## Checklist Results Report

Not yet run. Before implementation begins, run this PRD through the BMAD PM checklist (`pm-checklist` in your BMAD installation) and attach the results here. Known gaps to resolve during that pass: exact per-unit UUID/byte confirmation (flagged in Technical Assumptions), and a decision on whether auto-reconnect and a packaged installer are in-scope stretch goals or explicitly out of scope for v1.

## Next Steps

### UX Expert Prompt

Not required for v1 — this is a single-user utility app with a minimal control surface (a handful of buttons and live numeric telemetry), not a product needing a dedicated UX pass. Revisit only if the UI scope grows (e.g. workout programs, multi-device support).

### Architect Prompt

Using this PRD as input, design the technical architecture for a Python application with three cleanly separated layers — BLE transport (`bleak`), FitShow protocol codec (pure, hardware-independent, per Epic 2), and a thin UI/telemetry-logging layer (per Epic 4) — favoring a structure where the protocol codec can be unit-tested with no hardware and no event loop, and where the app-level control actions (Story 3.2) are the single choke point enforcing the start-speed gate and the speed/incline safety clamps (FR7–FR9, NFR3).

---

## Appendix A — FitShow BLE Protocol Reference (reverse-engineered facts)

This appendix captures the technical findings this PRD is based on. Source: analysis of the `fitshowtreadmill` module in the open-source **QDomyos-Zwift** project (GPLv3), `github.com/cagnulein/qdomyos-zwift`, `src/devices/fitshowtreadmill/`. These are factual protocol details (UUIDs, byte layouts, state-machine behavior) being reimplemented independently for this project — see the License Note in Background Context.

### Transport / GATT layout

The exact UUIDs vary slightly by FitShow module batch/variant. A real implementation must discover services at connect time (Epic 1, Story 1.3) and match against this known set rather than hardcoding one:

- Service: one of `0xfff0`, `0xffe0`, or a vendor-specific long UUID (`0000ae00-0000-1000-8000-00805f9b34fb`, the "nobleproconnect" variant).
- Write characteristic: one of `0xffe1`, `0xfff2`, `0xae01`.
- Notify characteristic: one of `0xffe4`, `0xfff1`, `0xae02`.
- A separate standard BLE service, `0x1814` (Running Speed and Cadence), may also be present and can supplement cadence data, but is not the control path.

### Frame format

```
byte 0:      0x02                     (STX / header)
bytes 1..N:  payload                  (command bytes, see below)
byte N+1:    XOR checksum of payload  (XOR of all payload bytes)
byte N+2:    0x03                     (ETX / footer)
```

Verified example: payload `[0x53, 0x03]` → full frame `02 53 03 50 03` (checksum `0x50 = 0x53 ^ 0x03`).

### Command payloads (all begin with `0x53`, the "SYS_CONTROL" command family byte)

| Sub-command | Byte 1 (after `0x53`) | Remaining payload bytes | Meaning |
|---|---|---|---|
| Start | `0x01` | `sport_id` (4 bytes, little-endian, usually `0` for treadmill), `mode` (`0` = normal), `0x00`, `0x00`, `0x00` | Begin a workout (device enters start countdown) |
| Target speed/incline | `0x02` | `speed_byte` (round(speed_mph × 10)), `incline_byte` | Set target speed/incline. **Only takes effect once device is in RUNNING state — see gating behavior below.** |
| Stop | n/a — single code | code `0x03` | Stop |
| Pause | n/a — single code | code `0x06` (standard) or `0x0a` (on the `merach_t12` module variant) | Pause |

Notes:
- Speed is always expressed in the device's internal unit of **miles × 10** (i.e. mph ×10), regardless of the app's display unit — convert km/h ↔ mph in the codec, not in the UI.
- Incline scale may need ×2 on some "noblepro" module variants — confirm against real hardware (Epic 1, Story 1.3 note).

### Incoming notifications

- Command byte `0x51` = **STATUS** frame. The following byte is the status code:
  - `2` = start countdown in progress (a further byte carries remaining seconds)
  - `3` = **RUNNING** (confirmed actively moving — this is the signal the start-speed gate waits for)
  - `4` = stopped
  - `10` (`0x0a`) = paused (also reused as the Pause *command* code on the `merach_t12` variant — don't conflate the two in code)
  - other codes exist for error/safety-stop/study states and should be mapped to named states, not left as raw integers
- Command byte `0x50` = **INFO** frame (model, date, speed, incline, totals — exact sub-layout to confirm against real device traffic).
- Command byte `0x52` = **DATA** frame (sport/telemetry data stream).

### Critical behavioral quirk — the "start-speed gate"

The treadmill **acknowledges** a target speed/incline command sent while it is still in the start countdown, but **does not apply it**. The command only takes effect once a STATUS frame reports `RUNNING` (code `3`). The reference implementation handles this by: on Start, remembering the most recently requested speed/incline; withholding any new target command until RUNNING is confirmed; and discarding the pending target if a Stop/Pause/End status arrives first. This is almost certainly why naive control attempts (including, possibly, the official FitShow app if used too quickly after pressing Start) appear to "not support" speed control — the fix is to wait for RUNNING, not to find a different command.

### Open questions to resolve against the real device (`FS-9f1b07`)

1. Exact service/characteristic UUIDs this specific module exposes (log them per Story 1.3).
2. Exact byte layout of the `0x50` INFO and `0x52` DATA frames for this unit (distance/incline field offsets).
3. Whether this unit needs the ×2 incline scaling ("noblepro" variant) or the plain 1:1 scaling.
4. Confirm max achievable speed/incline from the device's own INFO frame rather than assuming defaults, to set FR8's clamp correctly.
