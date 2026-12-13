# Stage 1: Query engine, masking and SQL workbench

**Status:** Complete · 2026-12-12.

Implementation and workflow documentation are in place. The production policy
keeps cluster-name detection and supports explicit profile environments.
Unclassified connections require production confirmation. Query masking is on
by default and always used for query exports. Export all reruns against the
original input snapshot.

See the [Query workflow guide](../docs/query.md).

**Verification.** `just check` passed, including 203 tests and four terminal snapshots.
The 15 Stage 1 tests cover masking before SQL, the query limits, all three export
formats, named layouts, and the keyboard workflow with the simulator. Native
RabbitMQ checks remain open because the Docker daemon was unavailable. DuckDB
ran on Linux with CPython 3.13–3.15. Published wheel tags were checked for Windows
and macOS.

**Stage 2 handoff.** Reuse the shared masked projection and query engine. Add
process isolation before accepting agent-supplied SQL. Keep agent publishing
limited to profiles explicitly marked non-production and without production
signals.

## Outcome
A developer can run SQL over message metadata and contents, shape the result in a table and export it.

## Requirements
**Data sources**
- Saved sessions (existing SQLite history).
- Explicit snapshots taken from a queue. Warn that reading can requeue, reorder or mark messages redelivered; require the existing safety confirmations.
- Live streams: start from first, last, next, an offset or a timestamp, with follow. Bounded buffer **[default: 10,000 messages or 100 MB, oldest dropped]**, visibly indicated. Query refresh is manual or timed **[default: manual]**.
- Queues are never queried live.

**Engine**
- DuckDB is preferred. Verify it installs on Windows, macOS and Linux for every supported Python version. If not, report before choosing an alternative.
- Stable documented schema: a `messages` view with timestamp, source, vhost, exchange, routing key, offset or delivery info, properties, headers, payload size, decoded text, parsed JSON and decode status. Undecodable payloads stay queryable by metadata.
- Reuse the existing decoding code.
- Queries are sandboxed: no filesystem, network or extension access, and no extension downloads at runtime. Enforce timeout, row and memory limits **[default: 30 s, 10,000 rows, 512 MB]**. Queries are cancellable and never block the UI.

**Workbench UI**
- SQL editor, schema browser, results table, query history and named saved queries.
- Table: hide, show, reorder, sort, filter columns; open a row to see the full message. Layout is remembered with the saved query.
- Placement **[default: new Query tab before Exports]**.

**Export**
- CSV, JSONL and Parquet, honouring visible columns, order and filters. Choose all rows or the current result, and state when a result was truncated.
- Neutralise spreadsheet formulas in CSV **[default: on]**.

**Masking**
- User rules match JSON paths, headers, properties or column names **[default actions: redact; optional hash]**.
- Messages may declare masked fields, e.g. an `x-burrow-mask` header (confirm naming against existing conventions). Such declarations are on by default. Stage 5 adds catalog declarations.
- Effective rules are the union of all sources. A source can add masking but never remove the user's. Only the user can disable a rule, in settings.
- Applies to exports by default, with a toggle for on-screen views. Stored captures are not altered.
- Masked values must not be recoverable through SQL aliases, expressions or filters when masking is on: mask before data reaches the query engine.

## Out of scope
No-code builder (stage 7). Writing query results back to a broker.

## Acceptance
- Query a saved session by routing key and a nested JSON field; hide and reorder columns; export all three formats.
- Follow a stream and refresh a query while the buffer stays within limits.
- A query trying to read or write a file fails safely.
- A masked field appears in no query, alias or export.
