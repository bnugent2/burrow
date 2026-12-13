# Add-on: SQL workbench enhancements (autocomplete, errors, editor tools)

Read with `00-overview.md`; its rules and definition of done apply.

**Status:** Parts A, B and C complete · 2026-12-12.

Autocomplete uses the existing multi-line editor, with a caret-relative menu and
Ctrl+Space or F4. Automatic completion defaults to on. Field discovery samples
up to 64 projected messages on a worker and caches only field paths. The popup
uses Textual's existing editor and list widgets with no added dependencies.
See [SQL autocomplete](../docs/query.md#sql-autocomplete).

**Part A verification.** `just check` passed with 226 tests and four snapshots.
The 23 new unit and Pilot tests cover token replacement, quoting, masked field
discovery, Windows line endings, and typing during a delayed sample. The popup
was visually checked at 80×24 and 120×36. The Docker daemon was unavailable for
live RabbitMQ integration.

**Part B implementation.** The editor marks errors inline, lists them in a
problems panel, and offers explicit spelling fixes. F9 checks the editor and F8
jumps to the next problem. Automatic checking defaults to a 500 ms debounce.
Checks prepare statements against the empty workbench schema in the existing
sandbox. JSON path warnings use the masked field sample from Part A.
See [SQL diagnostics](../docs/query.md#sql-diagnostics).

**Part B verification.** `just check` passed with 240 tests and four terminal
snapshots. The 14 Part B tests cover statement boundaries, source ranges,
binding without execution, keyboard navigation, stale checks, and masked JSON
path warnings. The panel was visually checked at 80×24 and 120×36. Live
RabbitMQ integration remains unverified because the Docker daemon was unavailable.

**Part C handoff.** Reuse the diagnostic statement ranges for the
statement-under-cursor workflow and the shared sandbox for the plan view.

**Part C implementation.** SQL tabs have independent drafts, titles, caret
positions, and layouts. The default restore setting keeps draft text in a
private local file. Run uses the selection or caret statement and displays its
line range. Format changes clause spacing and is undoable. Plan uses the empty
workbench schema and disabled optimisation to plan the statement without
running it. See [Tabs, execution and plans](../docs/query.md#tabs-execution-and-plans).

**Part C verification.** `just check` passed with 249 tests and four terminal
snapshots. The nine Part C tests cover restore, unsaved close confirmation,
selection and caret execution, formatting and undo, and plans that do not
execute SQL. The tools were visually checked at 80×24 and 120×36. Live RabbitMQ
integration remains unverified because the Docker daemon was unavailable.

## Timing
Start after Stage 1 is complete and reviewed. Reuse its editor, schema, sandbox
and masking layer.

## Outcome
The workbench feels like a real SQL IDE. Deliver in three separately shippable parts, in order, pausing after each.

Keep completion, diagnostics and formatting logic in UI-independent modules. Check all key bindings for terminal and app conflicts.

## Part A: Autocomplete
- Popup that follows the cursor in the multi-line editor.
- Keywords, functions, tables, columns and nested JSON paths found in loaded data, inserted with correct quoting and JSON access syntax.
- Ctrl+Space opens, Up/Down selects, Tab or Enter accepts, Esc closes. With the popup closed, keys behave as before.
- Automatic popup while typing **[default: on]**.
- Discover fields off the UI thread, with bounded sampling, caching and refresh. The no-code builder should be able to reuse this.
- Never suggest masked values. Field names may be shown.

## Part B: Error highlighting
- Red underline or tinted background on faulty text, a line-number marker, and a message panel with jump to next error. A true wavy underline is not required.
- Check by parsing and binding with DuckDB **without executing**, inside the same sandbox. Verify how to do this and what positions it reports. If a position is unknown, mark the statement rather than guessing.
- Debounce checks, run off the UI thread and discard stale results **[default: 500 ms, on]**.
- "Did you mean" suggestions for unknown tables, columns and functions, applied only when the user accepts.
- Warn (not error) when a JSON path is absent from the sampled data.
- Errors must not reveal masked values.

## Part C: Editor tools
- Multiple query tabs with rename, close and unsaved markers; restore on restart **[default: on]**.
- Run selection, or the statement under the cursor. Show clearly what will run. Each statement obeys the existing limits and cancel.
- Format SQL, undoable, preserving comments and meaning. Propose any new dependency first; never format invalid SQL destructively.
- Explain plan view that does not execute the query.

## Later (do not build until asked)
Context-aware completion, table alias resolution and value suggestions from the data (masking applies).

## Verify first
What the pinned Textual version provides (`TextArea` SQL highlighting, inline suggestions, custom range styling). `textual-autocomplete` targets `Input`, so do not assume it works with `TextArea`. Only use DuckDB's autocomplete if it needs no runtime extension download.

## Acceptance
- Unit tests for completion and diagnostics across incomplete SQL, strings, comments, nested paths and multiple statements.
- Checking and explaining never execute a query.
- Pilot tests for popup behaviour and placement, error navigation, tabs and run-statement at the minimum terminal size.
- Typing stays responsive on a large session.
