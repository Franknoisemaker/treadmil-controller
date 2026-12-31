---
id: 2
type: spike
title: "Does the belt obey FitShow commands, and do its signals match?"
parent: epic-drive-the-treadmill
covers: [R5]
after: [6, 7, 8]
refined: true
hitl: true
risk: high
---

# Does the belt obey FitShow commands, and do its signals match?

## Description

The treadmill refused control over FTMS on 2026-12-28 but answers on its FitShow channel. No app has been seen moving this belt on command. The owner runs the rehearsed belt test on the real treadmill and records what the belt does and what the treadmill reports. The whole-run story (2.3) and the reconnect story (2.4) are built from the answer.

## Approach

The owner does every run, beside the belt, with nobody on it and the power plug within arm's reach. Film each run with the belt and the terminal both in view.

1. **Prepare.**
   - Read through one recorded rehearsal of each test, made after 2.6: `belt-test` and `belt-test --long`.
   - Know which breaker cuts the treadmill's socket.
   - Close every other app that uses the treadmill's Bluetooth. Have a way to use the Mac without Bluetooth, for run 5.
   - Stick a strip of tape across the belt and measure the belt's full loop length.
   - Run `fitshow-status --real`. It must report idle and a clear speed unit. If it does not, stop here.
2. **Plug run:** `belt-test --real --hold 60`. Once the belt moves, pull the plug. The app should report the lost connection and exit with an error; that is expected here. Plug the treadmill back in and check that the belt stays still.
3. **Stop run, twice:** `belt-test --real --hold 60`. Let the test finish by itself. On the film, count how often the tape passes in the 60 s: loop length times passes should be about 16 m at 1.0 km/h (57 s of running). About 25 m means the unit is wrong: go no further.
4. **Early Stop run:** `belt-test --real`. Press Ctrl-C as soon as start has been sent. Watch for 30 s whether the belt still begins to move.
5. **Lost-link run:** `belt-test --real --hold 120`. Once the belt moves, turn the Mac's Bluetooth off. Check that the app reports the lost connection and ends by itself. Watch the belt for 60 s. If it is still moving, turn Bluetooth on, run `listen` for 10 s to see whether the treadmill accepts a connection and what it reports, then pull the plug.
6. **Speed and pause run:** `belt-test --real --long`. Only after both Stop runs worked and the speed was right.
7. **Record.** Copy the recordings to `docs/hardware/captures/` and write the answers in `docs/hardware/fs-9f1b07.md`. Correct what the README and the app's safety texts say was never tried on this treadmill.

Every command starts with `uv run treadmill`. Pick the treadmill at the prompt: its name varies (`LJJ-071B9F` or `FS-9F1B07`), so check that its address is the one in the hardware record.

Stop the session if the belt does not obey start or Stop, or if the plug does not stop it (then use the breaker). Bring the control path back to the owner; do not try other command bytes at the treadmill.

Time box: two sittings. A question still open after that is recorded as open, with what was tried.

## Acceptance Criteria

1. **The plug is proven first**
   Verify: the hardware record says whether pulling the plug stopped the moving belt, about how long that took, and whether the belt stayed still when power came back.
2. **Obedience is known for each command**
   Verify: for start, target speed, pause, resume and stop, the hardware record gives the bytes sent, the treadmill's answer, and what the belt was seen to do.
3. **Ignored and dropped speeds are told apart**
   Verify: the record says whether there is a start countdown and how long it lasts, and what happened to a speed sent during it and to the same speed sent once running. It states whether 2.3 needs the start-speed gate.
4. **Stop during start-up is known**
   Verify: the record says whether an accepted Stop before the belt moves keeps it still, and whether speed 0 is reported while the belt is about to move.
5. **Each state has its signal**
   Verify: the record shows captured frames for idle, countdown (if any), running, paused and stopped, and the reported speed beside the speed seen on the film.
6. **The lost link is known**
   Verify: the record says whether the belt runs on or stops when Bluetooth drops, after how long, and whether the treadmill accepts a new connection while moving.
7. **The byte reference is corrected**
   Verify: in fitshow-bytes.md and ftms-bytes.md, every row seen in these runs is marked **device**, and any wrong row is corrected.
8. **The evidence is kept**
   Verify: each run's recording is in `docs/hardware/captures/`, marked as a real run.
9. **The speed unit is right**
   Verify: the record compares, at 1.0 km/h, the speed asked for, the speed reported over FTMS and the speed worked out from the tape on film, before any higher speed is sent.
10. **The owner accepts the answers**
    Verify: a dated `Decision:` line in this spike's Notes says whether the epic goes on over FitShow.

## References

- parent — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/epic-drive-the-treadmill.md, Requirements R5, Constraints C4 and C5, Boundaries
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/fitshow-bytes.md
- companion — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/ftms-bytes.md
- hardware — docs/hardware/fs-9f1b07.md, Limits and features, FTMS control: refused, FitShow channel: answers
- prd — docs/prd.md, Critical behavioral quirk — the "start-speed gate"
- guide — README.md, Belt test
- story — _bmad-output/initiative-treadmill-ble-control/tickets/epic-drive-the-treadmill/tickets/story-the-owner-rehearses-the-belt-test-with-fitshow-commands.md, both tests

## Notes

- Decision: 2026-12-28 — the owner agreed to try the plug first, at 1.0 km/h, with the app's Stop as its backup. This settles the plug question in epic C5.
- Decision: 2026-12-28 — a longer rehearsal (2.5) comes first, because the short belt test cannot do step 6.
- High risk: this is the first time an app moves this belt. Extra check: the two Stop runs must give the same result before step 6.
- From 2.6: Stop counts as confirmed only when speed is 0 and the state is a resting one, and the app then watches for 10 s more. Step 4 checks this against the real belt.
- Decision: 2026-12-28 — the time box of two sittings starts anew, because the belt never moved in the first one (owner).
- Decision: 2026-12-28 — the treadmill has no safety key; the plug is the only physical stop (owner).
- Decision: 2026-12-28 — the owner approved this ticket, rewritten for FitShow.
- Result: 2026-12-30 — first sitting over FitShow: the belt moved on command, the plug stopped it, one Stop run worked, and the belt ran on when Bluetooth dropped. See docs/hardware/fs-9f1b07.md, Belt test over FitShow.
- Still to do in the second sitting, after 2.7: two Stop runs with the tape count (criterion 9), Ctrl-C during the 3 s countdown (criterion 4), `listen` while the belt runs on after a lost link (criterion 6), and the speed and pause run (criteria 2, 3 and 5).
- From 2.5: the longer test is 'belt-test --real --long'. If it ends at the pause with 'reports, without being asked: stopped', this treadmill signals a pause as a stop (2ada 02 01 or 03): record that as its pause signal; the app must then learn it before resume can be tested.
- Result so far: 2026-12-28 — the treadmill refused "take control" in all four runs (`80 00 05`), so start was never sent. See docs/hardware/fs-9f1b07.md.
- Decision: 2026-12-28 — the owner agreed to a status check on the FitShow channel (`treadmill fitshow-status`). It asks one question and sends no command. It answered; see the result below.
- Result: 2026-12-28 — the FitShow channel answers the status question with "idle" (`02 51 00 51 03`). Control over it is untested.
- Decision: 2026-12-28 — the owner chose to control the belt over FitShow. 2.6 builds and rehearses that first; this spike was rewritten for it and waits for the owner's approval again.
- From 2.6: if the longer test ends at step 5 (pause) with 'without a command from this app: stopped' (or idle, ended), this treadmill signals our own pause that way: record it; the app must learn it before resume can be tested. The app never ends while Stop is unconfirmed and the link is up; check in the lost-link run that it ends by itself once Bluetooth is off.
- From 2.6: after the first real run, README.md and the confirmation texts in src/treadmill/cli.py still say that the FitShow commands (and the speed range question) were never tried on this treadmill; the --long text says so right beside 'its Stop worked'. Update them to what was tried (epic C5).
- From 2.7: if Stop is pressed just as the countdown ends, the treadmill may report the original start (2ad3 00 0d, 2ada 04) after it accepted Stop. The app then treats it as a new start, sends Stop once more and exits 1. When Stop is tried during the countdown, check in the recording whether that happens and whether the second Stop starts the belt again.
- Result: 2026-12-30 — second sitting: Stop, the lost link and the speed changes worked as hoped; a speed sent during the countdown is dropped; pause is ignored. See docs/hardware/fs-9f1b07.md, Second sitting.
- Decision: 2026-12-30 — pause and resume are left out (owner), so the open points about them above no longer apply.
- Result: 2026-12-30 — 10 passes of the tape took about 60 s when 1.0 km/h was asked for: the belt ran at about 1.6 km/h. The speed unit is miles per hour.
- Still to do, after 2.8: time 10 passes at 1.6 and at 3.2 km/h (about 55 to 60 s and 28 to 30 s), which proves the fix (criterion 9), and one run with Ctrl-C during the 3 s countdown (criterion 4).
- Result: 2026-12-31 — third sitting: the slowest speed is confirmed at about 1.6 km/h. 3.2 km/h was never applied, because the short test sends its speed during the countdown. After one Stop the treadmill stayed on "stopping" for 61 s with the belt still.
- Decision: 2026-12-31 — the epic goes on over FitShow (owner). This spike is closed; a second measured speed (criterion 9) and Stop during the countdown (criterion 4) move to the first real run of 2.3, before anyone walks on the belt.
