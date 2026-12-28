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
