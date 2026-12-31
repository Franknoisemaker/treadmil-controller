# FitShow bytes for this treadmill

What the app sends to and reads from the treadmill's FitShow channel (service `fff0`: write to `fff2`, answers on `fff1`). The treadmill refuses control over FTMS (docs/hardware/fs-9f1b07.md), so commands go here. Speed, distance and time are still read over FTMS (ftms-bytes.md).

There is no official specification to compare with. The **Source** column says how far each value can be trusted:

- **device**: seen on the real treadmill (docs/hardware/fs-9f1b07.md).
- **prd**: documented in docs/prd.md, Appendix A, for FitShow treadmills in general; not seen on this one.
- **unchecked**: general knowledge of the protocol; not seen on this one.

## Frame

`02`, the payload, the XOR of all payload bytes, `03`. Example: payload `53 03` is sent as `02 53 03 50 03`. Source: prd; the status question and its answer on the device fit it.

## Questions: nothing moves

| Question | Frame | Answer's payload | Source |
|---|---|---|---|
| Status | `02 51 51 03` | `51` + state | device: answered `02 51 00 51 03` in 0.12 s |
| Speed range | `02 50 02 52 03` | `50 02` + highest speed + lowest speed + unit | device: answered `02 50 02 64 0a 00 3c 03`, so 10.0 and 1.0 in tenths of a km/h |

The speed range shows the unit: tenths of a km/h give about 100 and 10 for this treadmill's 1.0 to 10.0 km/h, tenths of a mile per hour about 62 and 6.

## Commands

| Command | Payload | Source |
|---|---|---|
| Start | `53 01` + sport id `00 00 00 00` + mode `00` + `00 00 00` | device: the belt starts; answered `53 01 03` (3 looks like the countdown in seconds) |
| Target speed | `53 02` + speed + incline `00` | device: obeyed while running: the belt visibly sped up at 2.0 and slowed at 1.5; answered with the same bytes. Dropped during the countdown |
| Stop | `53 03` | device: the belt stops; answered with the same bytes. Repeated while stopping, it may start the belt again (docs/hardware/fs-9f1b07.md) |
| Pause: **not used** | `53 06`; `53 0a` on one other module variant | device: `53 06` is ignored, answered with only `53`; `53 0a` was not tried |
| Resume: **not used** | the same as start | device: a start sent to a running belt makes it report countdown 3 until Stop |

The speed byte is taken as tenths of a km/h, because the range answer fits only that. The belt's real speed has **not been measured** yet; docs/prd.md says tenths of a mile per hour, which would make the belt about 60% faster than asked.

The treadmill answered each command in about 0.1 s.

## States: the byte after `51`

| Byte | State | Source |
|---|---|---|
| `00` | idle | device: at rest, and about 1 to 3 s after a single Stop |
| `01` | ended | device: seen only after repeated Stops |
| `02` | start countdown; the next byte is the seconds left | device: 3, 2, 1 |
| `03` | running; then speed, incline and elapsed seconds (uint16) | device |
| `04` | stopping; then the same fields as running | device: right after Stop, until `00` or `01` |
| `05` | error | unchecked |
| `06` | stopped by the safety key | unchecked |
| `0a` | paused | prd |

A speed sent during the 3 s start countdown is answered but dropped: 2.0 showed as set for 1 s and then went back to 1.0 (device).
