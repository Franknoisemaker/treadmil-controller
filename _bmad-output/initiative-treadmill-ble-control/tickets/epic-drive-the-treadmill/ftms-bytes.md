# FTMS bytes for this treadmill

What the app sends to and reads from the treadmill's Fitness Machine Service (`1826`). Numbers are little-endian. Speeds are in units of 0.01 km/h.

The **Source** column says how far each value can be trusted:

- **device**: seen on the real treadmill (docs/hardware/fs-9f1b07.md).
- **spec 1.0**: matches the official FTMS specification, version 1.0 (page numbers are PDF pages).
- **partly checked**: the field and its order match FTMS 1.0, but its size or unit is defined in a separate Bluetooth document that was not checked.

Compared on 2026-12-28 with [FTMS 1.0](https://www.bluetooth.org/docman/handlers/downloaddoc.ashx?doc_id=423422), and accepted by the owner: no row was wrong. The [1.0.1 version](https://files.bluetooth.com/download/ftms_v1-0-1) could not be downloaded, so changes between the two were not checked. If a row turns out to be wrong, correct it here and in the app before the next real run.

## Commands: write to `2ad9`

| Command | Bytes | Source |
|---|---|---|
| Take control | `00` | device: understood, but refused (`80 00 05`) |
| Set target speed | `02` + speed (uint16); 1.0 km/h is `02 64 00`, 10.0 km/h is `02 e8 03` | spec 1.0, p. 51 |
| Start or resume | `07` | spec 1.0, p. 52 |
| Stop | `08 01` | spec 1.0, p. 52, 58 |
| Pause | `08 02` | spec 1.0, p. 52, 58 |

## Replies: indications on `2ad9`

`80`, then the command code being answered, then the result. For example, `80 00 01` means control was granted.

| Result | Meaning | Source |
|---|---|---|
| `01` | success | spec 1.0, p. 64 |
| `02` | command not supported | spec 1.0, p. 65 |
| `03` | invalid parameter | spec 1.0, p. 65 |
| `04` | operation failed | spec 1.0, p. 65 |
| `05` | control not permitted | device |

## Treadmill data: notifications on `2acd`

This unit sends 15 bytes about once a second. Example, belt idle: `84 05` followed by 13 zero bytes.

| Offset | Field | Size | Source |
|---|---|---|---|
| 0 | flags, `0x0584` | uint16 | device |
| 2 | speed, 0.01 km/h (present when flag bit 0 is 0) | uint16 | partly checked |
| 4 | total distance, m (flag bit 2) | uint24 | partly checked |
| 7 | energy: total, per hour, per minute (flag bit 7) | uint16, uint16, uint8 | partly checked |
| 12 | heart rate (flag bit 8) | uint8 | partly checked |
| 13 | elapsed time, s (flag bit 10) | uint16 | partly checked |

The field sizes add up to the 15 bytes the device sends. Only idle frames, all zero after the flags, have been captured.

## State signals

| Channel | Bytes | Meaning | Source |
|---|---|---|---|
| `2ad3` | `00 01` | idle | device |
| `2ad3` | `00 0d` | manual mode (running) | spec 1.0, p. 48 |
| `2ad3` | `00 0e` | pre-workout | spec 1.0, p. 48 |
| `2ada` | `02 01` / `02 02` | stopped / paused | spec 1.0, p. 67 |
| `2ada` | `03` | stopped by the safety key | spec 1.0, p. 67 |
| `2ada` | `04` | started or resumed | spec 1.0, p. 67 |
| `2ada` | `05` + speed (uint16) | target speed changed | spec 1.0, p. 67 |
| `2ada` | `ff` | control lost | spec 1.0, p. 68 |

Which of these this unit really sends, and whether it has a start countdown, is for the belt test to find out (OQ-2).

FTMS 1.0 (pp. 67-69) describes stopped, paused and started on `2ada` as actions by the user, and asks for a change made by one app to be sent to the *other* connected apps. This unit may therefore send none of them after our own commands.
