# Stage 3: Routing key filters, route dry run, message diff

**Status:** Complete · 2026-12-13.

Stream filters combine selected keys and topic patterns, show matched and total
buffered messages, and remember choices by connection and source by default.
Capture-only mode skips non-matches from the local buffer and saved history
while the broker's delivery and acknowledgement behavior still applies.

The dry run uses the shared routing model to show expected destinations and
explain matched and skipped bindings. It uses the entered routing key and
flags sender-selected distribution and unpredictable exchange types. Message
diffs apply the configured masks and declarations from both messages. The
default ignored fields are capture timestamps and message IDs in metadata and
properties. MCP exposes `route_dry_run` and `diff_messages`.

**Verification.** `just check` passed with 269 tests and four terminal snapshots.
Pilot covered following and paused filters, reopening a source, the routing
dialog, and comparing a baseline across Stream, Sessions, and Query using
synthetic messages. The dialogs were visually checked at 80×24. All three
integration tests passed against an isolated RabbitMQ 4.4.0 node on loopback.
The routing test compared predicted queues with actual deliveries for the
default, direct, topic, fanout, and headers exchanges, including alternate
routes and exchange-to-exchange cycles.

See [Inspect and monitor](../docs/inspect.md) and [Connect an agent](../docs/agents.md).

**Stage 4 handoff.** Use `routing.dry_run` to preview replay destinations and
reuse the shared masked projection when inspecting dead-letter messages.

## Routing key filtering (live streams and queues)
- Pick one or more keys from those bound or observed, or type a pattern using topic semantics (`*`, `#`).
- Non-matching messages are hidden by default. Option: capture matching only.
- Show matched and total counts. Clearing the filter reveals buffered messages unless capture-only was on.
- State in the UI that on queues Burrow still reads non-matching messages, with the usual delivery effects.
- Remember selections per source **[default: on]**.

## Route dry run
- Enter vhost, exchange, routing key and headers; see destinations and why each binding matched or did not. Nothing is published.
- Cover direct, fanout, topic, headers, default exchange, exchange-to-exchange bindings, cycles and alternate exchanges. Mark plugin exchange types as unpredictable.
- Extend `routing.py`; do not write a second router.

## Message diff
- Compare any two messages from live, saved or query views: metadata, headers and JSON fields.
- Ignore chosen fields **[default: timestamps and message IDs]**. Fall back to text or byte comparison. Masking applies.

## Agent tools
Add route dry run and message diff to MCP.

## Acceptance
Route results match a real isolated broker for each supported exchange type. Filters work while following and paused.
