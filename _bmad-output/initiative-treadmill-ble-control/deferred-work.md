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

### DW-6: If Stop is pressed just as the start countdown ends, a late report of the original start can look like a new start, and the app then sends a second Stop while the treadmill is stopping.
origin: spec-deferred e50dd83d97c2
location: src/treadmill/control.py, Controller.on_data and _starts_again
source_spec: `tickets/epic-drive-the-treadmill/tickets/story-stop-cannot-start-the-belt-again-plan.md`
severity: medium
reason: In the capture of 17:12:22 the start notices (2ad3 00 0d, 2ada 04) came about 0.15 s after fff1 first said running, and Stop is answered in about 0.1 s, so the order is possible. Criterion 4 asks for Stop on any such report after acceptance. Settled by 2.2: press Stop as the countdown ends and read the recording. Noted on 2.2. (declared severity: medium (unverified))
status: open

### DW-7: The prompt of the short real belt test still says that the power plug has not been tried on a moving belt.
origin: spec-deferred 218994a436d0
location: src/treadmill/cli.py, SAFETY_CONDITIONS
source_spec: `tickets/epic-drive-the-treadmill/tickets/story-stop-cannot-start-the-belt-again-plan.md`
severity: low
reason: docs/hardware/fs-9f1b07.md, Belt test over FitShow, records the plug run of 2026-12-30 17:08: the belt stopped after unplugging. The sentence is from before this change and errs on the careful side.
status: open

### DW-8: The prompt of the real status check still says that nobody has tried the speed range question on this treadmill.
origin: spec-deferred 3525655c9586
location: src/treadmill/cli.py, STATUS_CONDITIONS
source_spec: `tickets/epic-drive-the-treadmill/tickets/story-stop-cannot-start-the-belt-again-plan.md`
severity: low
reason: The capture fitshow-status-2026-12-30-170753-real.jsonl shows the question asked and answered (02 50 02 64 0a 00 3c 03). The sentence is from before this change and errs on the careful side. The note "From 2.6" on 2.2 already names it.
status: open

### DW-9: When the terminal is closed and the treadmill then stays on "stopping", the app never ends by itself.
origin: spec-deferred 70524ff456ef
location: src/treadmill/session.py, _keys; src/treadmill/control.py, Controller._stop
source_spec: `tickets/epic-drive-the-treadmill/tickets/story-the-owner-controls-a-whole-run-from-the-terminal-plan.md`
severity: medium
reason: After SIGHUP or the end of input nobody can press the standstill key, and Stop is followed until the connection drops. The process keeps the Bluetooth connection (the treadmill accepts only one) and keeps the Mac awake until the plug is pulled or the process is killed with SIGKILL. The endless wait is from 2.7; ending without a confirmation needs a decision by the owner.
status: open

### DW-10: An "idle" answer that left the treadmill just before Start can arrive after the first speed report, and the app then stops the run by itself.
origin: spec-deferred 1f13ffae9c1a
location: src/treadmill/control.py, Controller._on_state and _on_speed
source_spec: `tickets/epic-drive-the-treadmill/tickets/story-the-owner-reconnects-after-the-link-drops-plan.md`
severity: medium
reason: `_on_speed` sets `was_active` at the first set speed above 0 after start; a late "idle" on fff1 then counts in `_on_state` as the treadmill having ended the run, and Stop is sent. The implementer reproduced it on the baseline commit, so it is older than this change. It fails on the safe side, but ends a run that was fine, and can rarely fail a test. This story may not change the existing automatic Stops.
status: open
