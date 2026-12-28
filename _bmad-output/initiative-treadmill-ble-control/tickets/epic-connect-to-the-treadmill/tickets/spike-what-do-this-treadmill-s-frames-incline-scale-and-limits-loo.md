---
id: 2
type: spike
title: "What do this treadmill's frames, incline scale and limits look like?"
parent: epic-connect-to-the-treadmill
covers: [R5]
after: [1]
refined: true
hitl: true
risk: high
---

# What do this treadmill's frames, incline scale and limits look like?

## Description

Appendix A gives reference values from many FitShow units, not this one. Epic 2's parser, target encoder and safety clamp wait on three answers for `FS-9f1b07`: the byte layout of INFO (`0x50`) and DATA (`0x52`) frames (OQ-2), whether incline is 1:1 or ×2 (OQ-3), and the real max speed and incline (OQ-4). The owner operates the treadmill from its own console while story 1's app records; the app sends nothing.

## Approach

1. Extend story 1's listener to also save every raw frame with a timestamp to a capture file.
2. The owner runs a scripted session from the console, noting the console's displayed values with times: belt idle; start; hold speed 2.0, then 4.0, then 6.0 (in the console's unit); incline 0, 2, 4; pause; resume; stop.
3. Match the captured frames to the noted values to find which bytes carry status, speed, incline and distance, and in which unit (mph×10 or km/h×10).
4. Find the max speed and incline in the INFO frame and check them against the console's own maximums.
5. Time box: two sittings at the treadmill. If a question is still open after that, record it as open with what was tried.

## Acceptance Criteria

1. **The frame layouts are decoded**
   Verify: `docs/hardware/fs-9f1b07.md` gives the byte offsets for status, speed, incline and distance in INFO and DATA frames, each matched to at least two console readings.
2. **The speed unit and incline scale are settled**
   Verify: the same file states the unit (mph×10 or km/h×10) and the incline factor (1 or 2), each with the frames that prove it.
3. **The real limits are known**
   Verify: the same file states max speed and max incline, from the INFO frame and confirmed on the console.
4. **Evidence is kept**
   Verify: the capture file and the owner's notes are saved under `docs/hardware/captures/`.
5. **The owner accepts the answers**
   Verify: a dated `Decision:` line in this spike's Notes.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-connect-to-the-treadmill/epic-connect-to-the-treadmill.md, Requirements R5
- prd — docs/prd.md, Appendix A "Incoming notifications" and "Open questions to resolve against the real device"
- prd — _bmad-output/initiative-treadmill-ble-control/prd-treadmill-ble-control/prd-treadmill-ble-control.md, Deferred decisions and risks (OQ-2..OQ-4)

## Notes

- High risk: a wrong unit or scale would make Epic 2's speed clamp unsafe. Extra check: one value per answer is re-read on a second day.
- Answers feed epic-drive-the-treadmill (parser, target encoder, clamp).
- 2026-12-27 from story 1: no console exists, and the unit speaks standard FTMS (1826): speed 1-10 km/h, no incline, target speed settable via 2ad9, treadmill data on 2acd at 1 Hz. fff1 (FitShow) is silent. See docs/hardware/fs-9f1b07.md. Approach (console session) is not possible; replan before starting.
- Dropped: 2026-12-27 — the console session is impossible (no console); limits and lack of incline are recorded in docs/hardware/fs-9f1b07.md, and the frame check moves to Epic 2's belt test (2.2).
