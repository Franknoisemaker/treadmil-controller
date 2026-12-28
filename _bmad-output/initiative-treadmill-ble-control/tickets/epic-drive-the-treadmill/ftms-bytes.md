# FTMS bytes for this treadmill

What the app sends to and reads from the treadmill's Fitness Machine Service (`1826`). Numbers are little-endian. Speeds are in units of 0.01 km/h.

The **Source** column says how far each value can be trusted:

- **device**: seen on the real treadmill (docs/hardware/fs-9f1b07.md).
- **secondary**: matches public descriptions of the specification.
- **unchecked**: written from general knowledge of FTMS. The official document could not be opened on 2026-12-27.

Before the belt test, the owner compares every row that is not **device** with the official [FTMS 1.0.1 specification](https://files.bluetooth.com/download/ftms_v1-0-1). If a row is wrong, correct it here and in the app first.

## Commands: write to `2ad9`

| Command | Bytes | Source |
|---|---|---|
| Take control | `00` | secondary |
| Set target speed | `02` + speed (uint16); 1.0 km/h is `02 64 00`, 10.0 km/h is `02 e8 03` | code: secondary; layout: unchecked |
| Start or resume | `07` | secondary |
| Stop | `08 01` | secondary |
| Pause | `08 02` | secondary |

## Replies: indications on `2ad9`

`80`, then the command code being answered, then the result. For example, `80 00 01` means control was granted.

| Result | Meaning | Source |
|---|---|---|
| `01` | success | secondary |
| `02` | command not supported | unchecked |
| `03` | invalid parameter | unchecked |
| `04` | operation failed | unchecked |
| `05` | control not permitted | unchecked |

## Treadmill data: notifications on `2acd`

This unit sends 15 bytes about once a second. Example, belt idle: `84 05` followed by 13 zero bytes.

| Offset | Field | Size | Source |
|---|---|---|---|
| 0 | flags, `0x0584` | uint16 | device |
| 2 | speed, 0.01 km/h (present when flag bit 0 is 0) | uint16 | secondary |
| 4 | total distance, m (flag bit 2) | uint24 | secondary |
| 7 | energy: total, per hour, per minute (flag bit 7) | uint16, uint16, uint8 | unchecked |
| 12 | heart rate (flag bit 8) | uint8 | unchecked |
| 13 | elapsed time, s (flag bit 10) | uint16 | secondary |

The field sizes add up to the 15 bytes the device sends. Only idle frames, all zero after the flags, have been captured.

## State signals

| Channel | Bytes | Meaning | Source |
|---|---|---|---|
| `2ad3` | `00 01` | idle | device |
| `2ad3` | `00 0d` | manual mode (running) | unchecked |
| `2ad3` | `00 0e` | pre-workout | unchecked |
| `2ada` | `02 01` / `02 02` | stopped / paused | unchecked |
| `2ada` | `03` | stopped by the safety key | unchecked |
| `2ada` | `04` | started or resumed | unchecked |
| `2ada` | `05` + speed (uint16) | target speed changed | unchecked |
| `2ada` | `ff` | control lost | unchecked |

Which of these this unit really sends, and whether it has a start countdown, is for the belt test to find out (OQ-2).
