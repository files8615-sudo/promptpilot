# Release Notes

## v2.1.0 - 2026-04-20

### Summary
This release hardens the platform across backend replay integrity, queue durability, admission controls, and extension transport boundaries.

### Changes
- Fixed SSE replay integrity so event IDs are contiguous and stable across reconnects.
- Added queue durability with reserve/ack leases and inflight recovery to eliminate pop-and-lose failures.
- Aligned v2 admission with direct-path behavior by enforcing pre-enqueue cost gating and idempotency keys.
- Moved extension suggestion and optimization traffic to background messaging only, removing direct content-script network calls.
- Added regression coverage for replay, queue recovery, admission parity, and extension transport isolation.

### Validation
- Backend regression suite: 8 passed.
- Extension regression suite: 10 passed.
- Extension lint: passed after final warning cleanup.
