# Stage 7: No-code query builder

**Status:** Implementation complete · 2026-12-13. Focused and integration checks passed. The full repository test run timed out.

The Query workbench now opens Builder drafts in their own tabs. Choose a source using the existing Query controls, then select fields, add filters, group, sort, and set a limit. Builder previews bind values and use the Stage 1 engine, masking, and export path. The generated SQL can be opened in a new editor tab. Named queries and restored workbench tabs keep their Builder steps.

[Query Builder workflow](../docs/query.md#build-a-query-without-sql)

**Verification.** At 80 × 24, the keyboard walkthrough filtered and grouped a seeded SQLite capture, exported all matching rows to CSV, saved and reopened the Builder query, and ran the generated SQL with the same result. It used the simulator for the connection. Nine focused Query tests passed with temporary files on a RAM-backed filesystem, and all eight integration tests passed against an isolated RabbitMQ 4.4 broker. Lint, import contracts, type checks, and the strict docs build passed. The full `just check` run timed out in the test suite.

**Decisions.** The first version uses keyboard forms. For a future cross-source join, require the user to pick two explicit input snapshots and define a row budget before enabling preview.

## Outcome
A developer who does not want to write SQL can do the common data exploration tasks in the workbench.

## Requirements
- Keyboard-driven steps: choose source, select and rename fields (including nested JSON), filter, derive simple columns, group and aggregate, sort, limit.
- Live preview using the stage 1 engine, limits and masking. No second execution path.
- Always show the generated SQL; allow "open as SQL" (one way **[default]**).
- Save, reload and export like SQL queries.
- Offer field and value suggestions from the data, never exposing masked values.
- Quote identifiers and parameterise values.
- Usable at the minimum supported terminal size.

## Nice to have
- Some sort of drag and drop node like editor. Though I'm unsure how well that would work in a TUI
## Out of scope
Joins across sources unless trivial; propose them in your report.

## Acceptance
Filter, group and export a session without typing SQL. Generated SQL returns the same result as the preview.
