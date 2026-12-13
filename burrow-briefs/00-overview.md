# Burrow feature programme: overview

Read this before any stage brief, and keep it in context for every stage.

## Goal
Turn Burrow into a place where developers can explore, query and test RabbitMQ messages, and let the AI agents already installed on their machines use the same capabilities. Burrow does not host, run or pay for any AI model.

## Users
Transmax developers, mostly working with test data during development. Windows first; macOS and Linux supported.

## Stages (deliver in order, one at a time)
| Stage | Brief | Depends on | Status |
| --- | --- | --- | --- |
| 1 | [Query engine, masking, SQL workbench](01-query-workbench.md) | none | Complete · 2026-12-12 |
| 2 | [MCP server and agent integration](02-agent-integration.md) | 1 | Implementation complete · 2026-12-13 · Windows client check pending |
| 3 | [Routing key filters, route dry run, message diff](03-routing-and-diff.md) | 1, 2 | Complete · 2026-12-13 |
| 4 | [Dead-letter workbench, payload templates](04-dead-letters-and-templates.md) | 1, 2, 3 | Implementation complete · 2026-12-13 |
| 5 | [Remote catalogs and catalog publishing](05-remote-catalogs.md) | 1, 2, 4 | Complete · 2026-12-13 |
| 6 | [Watch rules and headless assertions](06-watches-and-assertions.md) | 1, 2, 3 | Complete · 2026-12-13 |
| 7 | [No-code query builder](07-nocode-builder.md) | 1 | Implementation complete · 2026-12-13 · Full suite check timed out |
| 8 | [SQL workbench enhancements](08-sql-autocomplete.md) | 1 | Complete · 2026-12-12 |

Update the status here and in the stage brief when implementation and verification are complete.
Record any acceptance check that could only be exercised with the simulator.

## Before you start
- Read `AGENTS.md`, `CONTRIBUTING.md` and `README.md`.
- These briefs were written from a handoff summary, not the source. Verify every assumption against the code. If the code contradicts a brief, stop and report it.
- Do not commit unless asked. Do not touch or transfer the root file `test`.
- Keep credentials, captures and internal payloads private. Use the simulator or an isolated broker.

## Rules for every stage
- Put logic in UI-independent modules so the TUI, CLI and MCP share it. Use workers for I/O and Textual messages between widgets.
- Where behaviour is a matter of preference, make it configurable with a sensible default, exposed in Settings and documented.
- These are NOT configurable off: production confirmations, read-only profile restrictions, TLS checks, explicit confirmation for broker mutations made in the TUI. Agents can never purge or delete broker resources.
- A profile whose environment is unknown is treated as production.
- All masking goes through the single masking layer built in stage 1.
- Settings stays the last tab. Keyboard access is required for everything.
- Items marked **[default]** were chosen while writing the brief. Keep them configurable where practical and list any you change.

## Definition of done (each stage)
1. Before coding, post a short plan: modules touched, new dependencies, open questions.
2. Acceptance criteria met, with unit tests and Textual Pilot tests for new workflows.
3. `just check` passes. Run integration tests if a broker is available; say so if not.
4. Docs updated under `docs/`.
5. End with a report: what changed, what was verified, what was not, decisions made, and anything the next stage needs to know.
6. Do not start the next stage.
