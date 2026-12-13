# Stage 4: Dead-letter workbench and payload templates

**Status** · Implementation complete · 2026-12-13.

The Topology workbench discovers and marks dead-letter queues, groups masked
snapshots by the latest death header, and previews replay routes. Copy keeps
the originals. Move acknowledges an original only after RabbitMQ confirms that
its replacement was routed. The workbench reports each outcome.

Both composers support opt-in templates and send the first payload shown in
review. Delivery Stream renders subsequent batches independently. Collections
with templates export as version 2. Version 1 imports retain their literal
bodies. MCP can preview templates and replay copies under Stage 2 permissions.

**Verification.** All eight integration tests passed against an isolated
RabbitMQ 4.4.0 node, including Copy, Move, an unroutable publish, and interruption
after a confirmed replacement. The docs build passed and the workbench and
confirmation were visually checked at 80×24. The subsequent full `just check`
passed during Stage 5 verification.

See [Inspect and replay dead letters](../docs/dead-letters.md),
[Publish and test](../docs/publish.md#render-a-payload-template), and
[Connect an agent](../docs/agents.md).

**Stage 5 handoff.** Preserve the template flag and both collection versions
when adding remote sources.

## Dead-letter workbench
- Find dead-letter queues from topology and policies; let the user mark others.
- Group by reason, original queue, exchange and routing key, using death headers. Handle missing or malformed headers.
- Inspecting follows stage 1 snapshot warnings.
- Replay selected messages to the original route or a chosen one, with a preview, confirmation, rate limit and production confirmation.
- **Copy is the default** and leaves originals. Move is explicit: warn that other messages may be requeued and reordered; remove an original only after the broker confirms the republish and that it was routed. Never lose a message on failure or interruption; duplicates are preferable and must be disclosed.
- Show per-message results.

## Payload templates
- Catalog entries accept variables: UUID, timestamp, sequence, random value, user-prompted value.
- Preview the rendered message before publishing. Batch publishing renders each message separately.
- No arbitrary code execution. Unknown or missing variables block publishing.
- Existing catalog files still import unchanged; version the format if needed.

## Agent tools
MCP may list and group dead letters (if snapshots are permitted) and render templates. Replay through MCP is copy-only and follows stage 2 publish permissions.

## Acceptance
Integration tests for copy and move, including an interrupted move with no message loss.
