### DW-1: Stop counts as confirmed at the first report of speed 0, even if the belt had not begun to move.
origin: spec-deferred b43bf2cf2eb5
location: src/treadmill/control.py, Controller._wait_for_standstill
source_spec: `tickets/epic-drive-the-treadmill/tickets/story-the-owner-rehearses-the-belt-test-on-a-simulated-treadmill-plan.md`
severity: high
reason: During a start countdown the speed is already 0, so the app would say "Stopped" while the belt might still start. Settled by the belt test (2.2): does this treadmill have a countdown, and does an accepted Stop cancel it? (declared severity: high (unverified))
status: open

### DW-2: If the Mac goes to sleep during a long hold on the real belt, the timed Stop is not sent until it wakes.
origin: spec-deferred 081bf5b7bd38
location: src/treadmill/belt_test.py, run_test (the hold)
source_spec: `tickets/epic-drive-the-treadmill/tickets/story-the-owner-rehearses-the-belt-test-on-a-simulated-treadmill-plan.md`
severity: medium
reason: Nothing in the app keeps the Mac awake. The default hold is 20 s, but --hold has no upper limit, and 2.3 brings longer runs. Settled by: does macOS sleep when idle while a Bluetooth connection is active, on the owner's settings? (declared severity: medium (unverified))
status: open

### DW-3: Stop sent while the belt already stands still, in the pause or in a start or resume countdown, is confirmed by the first report of speed 0.
origin: spec-deferred 3ded8d995113
location: src/treadmill/control.py, Controller._wait_for_standstill
source_spec: `tickets/epic-drive-the-treadmill/tickets/story-the-owner-rehearses-speed-changes-pause-and-resume-plan.md`
severity: high
reason: That speed 0 does not show that Stop worked: if the treadmill accepts Stop but lets a countdown run on, the app says "Stopped" and exits 0 just before the belt moves. The code is from 2.1 (see DW-1); the longer test reaches it in more places. Settled by 2.2, step 4: does an accepted Stop cancel a countdown? (declared severity: high (unverified))
status: open

### DW-4: A treadmill that signals our own Pause as "stopped" (2ada 02 01 or 03) would end the longer test at the pause.
origin: spec-deferred 890d5e8b30fb
location: src/treadmill/control.py, Controller.on_data
source_spec: `tickets/epic-drive-the-treadmill/tickets/story-the-owner-rehearses-speed-changes-pause-and-resume-plan.md`
severity: medium
reason: Only 2ada 02 02 is expected after Pause; the other two end the run with Stop and exit 1, so resume is not tried. It is safe, and the signal is recorded. Settled by 2.2, step 6: what does this treadmill send when paused? Noted on 2.2. (declared severity: medium (unverified))
status: open

### DW-5: In the short belt test, a start that is sent again can restart a belt that somebody has just paused at the treadmill.
origin: spec-deferred c35936c63f4e
location: src/treadmill/control.py, Controller._send; src/treadmill/belt_test.py, run_test
source_spec: `tickets/epic-drive-the-treadmill/tickets/story-the-owner-rehearses-speed-changes-pause-and-resume-plan.md`
severity: medium
reason: Reproduced on the simulator: the first start arrives but its write is never confirmed, the belt is paused by hand, and the second `07` starts it again; the test then ends as "completed", exit 0. It takes a lost write confirmation and a pause within about 3 s. The behaviour is from 2.1, whose test requires the short test to go on after a paused report, and this story must not change the short test. The longer test is protected.
status: open
