# Stage 6: Watch rules and headless assertions

**Status:** Complete · 2026-12-13.

Watch rules are stored per connection and source. Stream captures and Query
follows evaluate the same masked conditions while the TUI reads deliveries.
The existing Notifier emits a generic alert with a configurable 30-second
default cooldown across the workspace.

`burrow expect` and MCP's `expect_messages` share the assertion engine. The
default is one match in 30 seconds, with a 100-delivery scan cap. The CLI can
signal `READY` on stderr, and MCP clients can request a readiness progress
notification. Native stream assertions use a separate consumer. Exchange taps
require explicit confirmation and a writable non-production profile. MCP taps
also require per-profile opt-in.

**Verification.** `just check` passed with 282 tests and four terminal snapshots.
Pilot covered watch editing and notification delivery with synthetic data in
Stream and Query, including the paused Stream display. The watch editor was
visually checked at 80×24. All five integration tests passed against an isolated
RabbitMQ 4.4.0 node. These verified immediate publish after readiness, temporary
tap cleanup on success and timeout, and an independent native stream consumer.
CLI exit codes and the MCP readiness and permission paths were also tested.

See [Watch and assert messages](../docs/watches.md).

## Watch rules
- Match on routing key, headers, properties or JSON fields over a source being read. Reuse the stage 1 and 3 matching logic.
- Run only while the TUI is open. No background service.
- Notify through the shared Notifier, rate limited. Notifications show no masked or full payload data.
- Warn before watching a queue because reading affects delivery.

## Headless assertions
- A CLI command such as `burrow expect`: source, condition, count and timeout **[default: 1 match, 30 s]**.
- Exit codes distinguish pass, fail and error. Optional JSON output, masked.
- Support streams without disturbing consumers. For exchange traffic, use a temporary exclusive auto-delete queue and binding; this creates broker objects, so respect read-only and production restrictions.
- State clearly when to start listening so a fast message is not missed; offer a ready signal.
- Expose to MCP under stage 2 permissions.

## Acceptance
Deterministic tests for match, timeout and connection failure; temporary objects are cleaned up.
