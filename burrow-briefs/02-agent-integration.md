# Stage 2: MCP server and agent integration

**Status:** Implementation complete · 2026-12-13. Native Windows client acceptance is pending.

Burrow serves 14 tools over local stdio through the official MCP Python SDK.
`burrow agents setup` previews the user-level registration and asks for approval
before applying it. The server rereads saved profiles for each call. Agent SQL
and exports use the shared query and masking code in a separate worker process
with a read-only capture connection and a restricted environment.

Queue snapshots and test publishing are off by default and require separate
profile opt-ins. Publishing requires an explicitly non-production profile and is
limited to 10 messages per call and per rolling minute for the same broker
identity. Production signals from the profile and broker take precedence.
See the [agent workflow guide](../docs/agents.md) for setup, limits and Settings.

**Verification.** `just check` passed with 256 tests and four terminal snapshots.
The seven Stage 2 tests cover the installed Linux stdio launcher, every tool,
masking, worker isolation, permission refusals, setup previews, and the Settings
workflow. Broker operations used the simulator or injected broker fakes. Live
RabbitMQ integration could not start because the Docker daemon was unavailable.
Claude Code and Codex registration formats were checked against official docs
and the PowerShell quoting was tested. Fresh setup in both clients on native
Windows still needs to be exercised.

**Stage 3 handoff.** The agent routing tool calls the shared `routing.trace`
function. Extend that core so routing changes reach the TUI and MCP together.

## Outcome
A user connects Claude Code, Codex or another MCP client in one step and asks it to investigate RabbitMQ. No TUI needs to be running.

## Requirements
- `burrow mcp` runs a local stdio server using existing profiles and shared modules.
- Setup helper, e.g. `burrow agents setup`, that detects supported clients, shows the exact change, and applies it only after approval. Also print manual config. Verify each client's current configuration format from its official docs.
- Agents must be able to discover what is possible: clear tool descriptions, a capabilities tool, the query schema and short guidance resources.
- Tools: list profiles (no secrets), inspect topology, trace routing, broker and queue health, list sessions, run SQL, take a bounded snapshot or stream read, list and read catalog entries, export to an allowed directory.
- Responses are paginated and size limited.

**Permissions**
- **[default]** Read-only. Queue snapshots are off by default because they affect delivery state.
- Publishing is opt-in per profile, only for profiles explicitly non-production, with rate and count limits **[default: 10 messages per call]**.
- Never: purge, delete, change topology or permissions, reveal credentials, or edit Burrow settings.
- Message payloads may be sent to the user's AI provider (approved). Masking is still applied to every response by default.
- Log agent actions locally, without payloads or secrets **[default: on]**.
- Treat message content as untrusted data in tool descriptions; it may contain instructions aimed at the agent.

**Limit to document**
These controls govern the MCP server only. An agent with shell access on the same machine may bypass them. Say so in the docs.

## Out of scope
Built-in chat, model hosting, API keys, controlling the TUI. If launching an installed agent from inside Burrow looks cheap, propose it in your report rather than building it.

## Acceptance
- Fresh setup works with Claude Code and Codex on Windows.
- Protocol tests cover every tool, permission refusals and masking.
- Publishing to a production, unknown or read-only profile is refused.
