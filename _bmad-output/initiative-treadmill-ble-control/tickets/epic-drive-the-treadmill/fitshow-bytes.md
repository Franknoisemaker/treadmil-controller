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
| Speed range | `02 50 02 52 03` | `50 02` + highest speed + lowest speed + unit | unchecked |

The speed range shows the unit: tenths of a km/h give about 100 and 10 for this treadmill's 1.0 to 10.0 km/h, tenths of a mile per hour about 62 and 6.

## Commands

| Command | Payload | Source |
|---|---|---|
| Start | `53 01` + sport id `00 00 00 00` + mode `00` + `00 00 00` | prd |
| Target speed | `53 02` + speed + incline `00` | prd |
| Stop | `53 03` | prd |
| Pause | `53 06`; `53 0a` on one other module variant | prd |
| Resume | the same as start | unchecked |

The unit of the speed byte is **not settled**: docs/prd.md says tenths of a mile per hour, but this treadmill reports its limits in km/h. A wrong guess makes the belt about 60% faster or 40% slower than asked.

How the treadmill answers a command is not documented. The belt test (2.2) records it.

## States: the byte after `51`

| Byte | State | Source |
|---|---|---|
| `00` | idle | device: seen with speed 0; the name is unchecked |
| `01` | ended | unchecked |
| `02` | start countdown; the next byte is the seconds left | prd |
| `03` | running | prd |
| `04` | stopped | prd |
| `05` | error | unchecked |
| `06` | stopped by the safety key | unchecked |
| `0a` | paused | prd |

A speed sent during the start countdown is accepted but not applied (docs/prd.md). Whether this treadmill has a countdown is for the belt test to find out.
