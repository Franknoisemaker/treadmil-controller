---
title: 'The owner connects to the treadmill and sees its live frames'
type: feature
ticket: '1'
created: '2026-12-01'
status: built
baseline_revision: '065a682d93e2a9a128469e09be2aa2d1b1860483'
route: full
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The repo has no code. The owner cannot yet reach `FS-9f1b07` from the Mac, and nobody knows which GATT layout this unit uses (OQ-1). Epic 2 is waiting on that answer.

**Approach:** Set up a Python package with `bleak` and `pytest`, and add a listen-only CLI that scans, flags `FS-` devices, lets the owner pick one, logs the GATT layout, picks write/notify channels from the Appendix A sets (falling back to config), and prints each notification as timestamped hex. The owner then records the real UUIDs and sample frames in `docs/hardware/fs-9f1b07.md`.

## Boundaries & Constraints

**Always:** Python 3.11+, `bleak`, `pytest`, run from source on macOS. Protocol facts come from docs/prd.md Appendix A only. Selection, channel picking and formatting are pure functions with no BLE imports, so they can be unit-tested without hardware. Every "nothing found" path or ambiguous path ends with a clear message and a non-zero exit, not a traceback.

**Never:** Write any GATT characteristic or send any command (this story only listens). Copy QDomyos-Zwift code. Parse frames: the codec and parser belong to Epic 2 (epic-drive-the-treadmill). Save frames to a capture file: that is spike 1.2. Reconnect or handle disconnects: Epic 2.

**Decisions (2026-12-01):** The fallback config is an optional, gitignored `config.toml` in the project root, with a committed `config.example.toml` and no CLI UUID flags. The README installs and runs with uv (`uv sync`, `uv run …`).

**Decisions (2026-12-27, owner, after the first hardware run):** The unit advertises as `LJJ-071B9F` (the FitShow app calls it `FS-9f1b07`). `LJJ-` is flagged alongside `FS-`, and `[scan] name_prefixes` in `config.toml` overrides the list. The treadmill has no console and sent no frames while idle on `fff1`, so `listen` also reads every readable characteristic and subscribes to every notify/indicate characteristic. Both remain listen-only: no command is written. Whether to send a status request, or to move live frames to Epic 2, is decided after the next run.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Scan lists | devices found, one named `FS-9f1b07` | indexed list of name and address; `FS-` rows carry a visible marker | — |
| Pick by index | `--index 2`, list has ≥3 | connects to row 2 only | out of range → "no matching device", exit 1 |
| Pick by name | `--name FS-9f1b07` | connects to the device with exactly that name | no exact match → "no matching device", exit 1 |
| No pick given | no flag, one or more `FS-` devices | prompts for an index | blank or invalid input → message, exit 1 |
| Nothing found | treadmill off / empty scan | "no matching device found" | exit 1, no traceback |
| Unique channels | exactly one known write + one known notify char | logs the picked UUIDs | — |
| Ambiguous / none | 0 or ≥2 candidates for either | says which was ambiguous, uses config UUIDs | config missing them → message, exit 1 |
| Stop | owner presses Ctrl-C while listening | unsubscribes, disconnects, exit 0 | — |

</frozen-after-approval>

## Code Map

- No application code exists yet; only `docs/prd.md` and `_bmad*` planning files. Everything below is new.
- `docs/prd.md` Appendix A "Transport / GATT layout": the known UUID sets. Short UUIDs expand to `0000xxxx-0000-1000-8000-00805f9b34fb`; `0000ae0x-...` follows the same pattern.
- Do not touch `_bmad/`, `_bmad-output/` (except this plan), `.claude/`, or `skills-lock.json`.

## Tasks & Acceptance

**Execution:**
- [x] `pyproject.toml` -- declare package `treadmill` (src layout), `requires-python >=3.11`, dependency `bleak`, `[dependency-groups] dev = ["pytest"]` (so `uv sync` installs it), console script `treadmill = treadmill.cli:main` -- fresh-checkout install (R1)
- [x] `.gitignore` -- Python/venv ignores plus local `config.toml` -- keep the owner's config out of git
- [x] `src/treadmill/__init__.py`, `src/treadmill/__main__.py` -- package with `python -m treadmill` support
- [x] `src/treadmill/devices.py` -- `is_treadmill_name(name)`, `format_device_list(devices)`, `select_device(devices, index=None, name=None)` over plain `(name, address)` records; `scan(timeout)` is the only function that imports bleak -- scan, flag, pick (R1)
- [x] `src/treadmill/gatt.py` -- `KNOWN_WRITE`/`KNOWN_NOTIFY` full-form UUID sets, `format_layout(services)` and `pick_channels(chars, fallback)`, all over plain records (uuid, properties) -- layout log and channel choice (R2)
- [x] `src/treadmill/config.py` -- load optional `config.toml` (`tomllib`), `[ble] write_uuid`, `notify_uuid`; a missing file means no fallback -- config fallback (R2)
- [x] `src/treadmill/cli.py` -- argparse with `scan` and `listen [--index N | --name NAME] [--config PATH] [--timeout S]`. `listen` connects, logs the layout, picks channels, calls `start_notify`, and prints `HH:MM:SS.mmm  02 51 03 ...` per notification until Ctrl-C -- live raw frames (R3)
- [x] `tests/test_devices.py`, `tests/test_gatt.py`, `tests/test_config.py` -- table tests for every matrix row that has no hardware in it (flagging, index/name/out-of-range/no match, unique/ambiguous/none channels with and without fallback, missing config, hex formatting)
- [x] `config.example.toml` -- commented example of the fallback UUIDs
- [x] `README.md` -- install with `uv sync`, `pytest`, `treadmill scan`, `treadmill listen`, the warning to close FitShow/Kinomap first (NFR4), and Ctrl-C to stop
- [x] `docs/hardware/fs-9f1b07.md` -- skeleton with sections for services, write UUID, notify UUID and a sample of raw frames; the owner fills it in from a real run (R4)

**Acceptance Criteria:**
- Given a fresh clone, when the owner follows the README, then `bleak` and `pytest` install, `treadmill --help` runs, and `pytest` passes.
- Given the powered treadmill with no other app connected, when the owner runs `treadmill scan`, then `FS-9f1b07` appears flagged with its address.
- Given a connection to `FS-9f1b07`, when discovery completes, then every service UUID is logged, and under it every characteristic UUID with its properties.
- Given the notify channel is picked, when the treadmill sends notifications, then each prints as timestamped unparsed hex until Ctrl-C.
- Given a successful real run, when the story closes, then `docs/hardware/fs-9f1b07.md` holds the real service, write and notify UUIDs and sample frames.

## Implementation Notes

- Implemented directly in the planning session, not by a subagent. `uv.lock` was added by `uv sync` and should be committed.
- Real scan run (treadmill off): 22 devices listed, no `FS-` device, "No matching device found.", exit 1, no traceback. The live scan also exposed columns going out of line past index 9; fixed, with a test.
- Added `tests/test_cli.py`, which uses a fake `BleakClient` to cover the matrix rows that involve Bluetooth (nothing found, channel failure, the Ctrl-C path: stop_notify then disconnect). The fake fails the test if anything calls `write_gatt_char`.

- 2026-12-27 follow-up after the owner's first real run. Changes: `LJJ-` prefix plus configurable `name_prefixes` (scan and listen gained `--config`), reading every readable value with a standard decoding for device-info text and the FTMS speed/incline ranges, and subscribing to every notify/indicate channel with frames tagged by channel. Reads and subscriptions use bleak handles, so duplicate UUIDs are safe. A failed read or subscribe is reported and listening continues. `docs/hardware/fs-9f1b07.md` now holds the real layout and channels. Tests: 76 passed. No reviewer subagent ran on this follow-up.

- 2026-12-27 second hardware run (owner, from the project folder): every readable value read, and live frames arrived on `2acd` (FTMS treadmill data, about 1 Hz while idle), on `2ad3`, and on the vendor channels `fec8`/`ffb1`. `fff1` stayed silent. All eight story requirements have now been seen on the real treadmill. Recorded in `docs/hardware/fs-9f1b07.md` and `docs/hardware/captures/2026-12-27-idle-listen.txt`. These findings call for a replan of ticket 1.2 and Epic 2: FTMS reports speed 1–10 km/h, no incline, and supports setting a target speed.

## Plan Change Log

## Review Triage Log

Pass 1 (quick lens): 0 high, 3 medium, 2 low, 2 false, 0 maybe-false. All three medium findings and the two low findings were patched. No loopback.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | `docs/hardware/fs-9f1b07.md` is still `_TO FILL_`; real-hardware ACs are proved only by fakes | false (as a code defect) | — | The plan's task makes this file a skeleton that the owner fills in from a real run (story `hitl: true`). It stays open as the owner's hardware step, not a code fix. |
| 2 | `_candidates` takes a set, so a UUID present twice is auto-picked and bleak then raises "Multiple Characteristics with this UUID" | medium | patch | Confirmed. Candidates are now one per characteristic, so duplicates count as "several". A config UUID that appears twice is rejected with a clear message. Tests added. |
| 3 | `--index` indexes a fresh scan that is never shown, so rows can shift between `scan` and `listen` | medium | patch | Confirmed. `listen` now always prints the list it indexes, and the README and `--help` say so (and that `--name` is safer). "Connecting to name (address)" already names the device before connecting. Test added. |
| 4a | An explicit `--config` path that does not exist is silently ignored | low | patch | Confirmed. `listen` now says "Config file not found" and exits 1. Test added. |
| 4b | `config.toml` is resolved relative to the current directory, not the project root | low | reject | The README runs every command from the project root via `uv run`, so the owner is unlikely to hit this. A fix would add path-resolution logic. |
| 5 | A short-form config UUID (`ffe1`) is rejected as "not a write characteristic" | low | patch | Confirmed. Config UUIDs are now normalised through `full_uuid`. Test added. |
| 6 | Config must hold both UUIDs even when only one channel is ambiguous | false | — | This matches the story's requirement 6 wording ("uses the write and notify UUIDs from config instead"), and the error message names which kind was ambiguous. |

## Design Notes

Bleak objects are turned into small records (`Device(name, address)`, `Char(uuid, properties)`) at the CLI edge, so the pure modules and tests never import bleak. Candidates: a write candidate is a known-write UUID whose properties include `write` or `write-without-response`, and a notify candidate is a known-notify UUID with `notify`. Exactly one of each means auto-pick. Otherwise the CLI uses the config values, after checking that those UUIDs exist on the device.

The hex line is `f"{ts:%H:%M:%S.%f}"[:-3] + "  " + data.hex(" ")`.

## Verification

**Commands:**
- `uv sync` -- expected: installs bleak and pytest cleanly
- `uv run pytest -q` -- expected: all pass
- `uv run treadmill --help` and `uv run treadmill scan --timeout 3` -- expected: no traceback (an empty scan says no device found)

**Manual checks (if no CLI):**
- Owner, beside the powered treadmill with other apps closed: `treadmill scan`, then `treadmill listen --name FS-9f1b07`. Check the layout log, the picked channels and the live hex frames, then fill in `docs/hardware/fs-9f1b07.md`.
