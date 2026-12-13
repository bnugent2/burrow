# Connect an agent to Burrow

Burrow runs a local Model Context Protocol (MCP) server over standard input and output. Claude Code, Codex, and other stdio MCP clients can inspect RabbitMQ while the TUI is closed. The server uses saved connection profiles and local captures and drafts. Model access is handled by the client.

## Register the server

Run the setup helper from your terminal.

```sh
burrow agents setup
```

The helper detects `claude` and `codex` on your PATH, shows the exact registration command and manual configuration, and asks before applying each user-level entry. Use `--client claude` or `--client codex` to choose one client, `--print-only` to preview, or `--config PATH` to use an alternate Burrow settings file.

If you prefer to register manually, run the command for your client. Use the installed Burrow executable's absolute path if the client has a different PATH. On Windows, use the `burrow.exe` launcher.

```sh
claude mcp add --transport stdio --scope user burrow -- burrow mcp
codex mcp add burrow -- burrow mcp
```

For clients that accept an `mcpServers` JSON object, merge in an entry like this:

```json
{
  "mcpServers": {
    "burrow": {
      "type": "stdio",
      "command": "burrow",
      "args": ["mcp"]
    }
  }
}
```

Codex also accepts this entry in your user `config.toml`:

```toml
[mcp_servers.burrow]
command = "burrow"
args = ["mcp"]
```

Restart your agent session and ask it to list Burrow's saved profiles and the ready message counts in a development virtual host. To try without a broker or local captures, register a separate server using `burrow mcp --demo` as its command.

For client-specific registration steps, see the respective guides. [Claude Code MCP setup](https://code.claude.com/docs/en/mcp#installing-mcp-servers) · [Codex MCP setup](https://developers.openai.com/codex/mcp)

## Investigate a broker or capture

1. Ask the agent to call `list_profiles` and use a development profile by name. For a delivery investigation, use `queue_health` to check ready and unacknowledged counts, then `route_dry_run` with the virtual host, exchange, routing key, and relevant headers.
2. To inspect recorded data, configure an absolute **Capture database** path in **Settings → Preferences**. Ask the agent to call `list_sessions` and identify the capture by source and ID.
3. Ask the agent to check `capabilities` for the current SQL schema and limits, then use `run_sql` with the chosen session ID. For instance, count deliveries by routing key with `SELECT routing_key, count(*) AS deliveries FROM messages GROUP BY routing_key ORDER BY deliveries DESC`.

Calls use the default profile when no profile is selected. A profile with a Kubernetes context and AMQP resource opens a temporary tunnel for the call.

| Tools | Result |
| --- | --- |
| `list_profiles`, `inspect_topology`, `trace_routing` | Profile names, exchanges, queues and bindings, or estimated routing destinations |
| `route_dry_run` | Paginated binding explanations or expected destinations in a selected virtual host |
| `broker_health`, `queue_health` | Node alarms, ready and unacknowledged depth, and consumer counts |
| `list_sessions`, `run_sql` | Saved capture IDs and one read-only DuckDB SELECT against the masked `messages` view |
| `diff_messages` | Masked differences between two saved messages, identified by session and `message_id` |
| `expect_messages` | Bounded masked assertions on native streams or approved exchange taps |
| `read_stream`, `snapshot_queue` | A bounded masked sample from a native stream or an opted-in classic or quorum queue |
| `list_catalog`, `read_catalog` | Local draft metadata and masked draft content |
| `list_shared_catalogs`, `search_shared_catalog`, `read_shared_catalog` | Configured shared aliases, cached entry metadata, and masked payloads |
| `render_template` | Masked rendered preview of an opted-in catalog payload |
| `list_dead_letter_queues`, `inspect_dead_letters` | Discovered or marked queues and a bounded sample grouped by masked death headers |
| `replay_dead_letters` | Route preview or confirmed Copy from the latest dead-letter sample |
| `export_query` | A new masked CSV, JSONL, or Parquet file under the approved export directory |
| `publish_test` | Confirmed plain-text test publishes through an opted-in profile |

List and query responses are paginated. Pass the returned `next_offset` with the same arguments for the next page. Use a stable `ORDER BY` for SQL pages. Each response is limited to 48 KiB of result JSON, with at most 100 items per page. A row too large for a page is reported as omitted. SQL is capped at 10,000 input messages or 8 MiB, 30 seconds, and 1,000 output rows. Lower query settings still apply. Broker samples collect at most 100 messages or 8 MiB and return the prefix that fits in one response.

## Choose what agents can do

- **Queue snapshots** are off by default. Enable **Allow agent queue snapshots** under **Settings → Connection** and save the profile. The profile must be writable and identified as non-production. The call must explicitly confirm the read and requeue effects. Requeueing can change order and mark messages redelivered.
- **Test publishing** is off by default. Set the profile's environment to **Non-production**, enable **Allow agent test publishing**, and save the profile. Each call must explicitly confirm the destination and messages. Burrow permits up to 10 messages per call and per rolling minute for a broker identity across local servers using the same settings file. Attempts count against the allowance, including failed batches. A broker-reported production cluster name takes precedence over profile opt-ins.
- **Dead letters** use the queue snapshot opt-in for discovery and sampling. Replay also requires test publishing permission and an explicitly non-production profile. Call `inspect_dead_letters` with `confirm: true` to read and requeue a sample. Pass its `sample_id` and selected message numbers to `replay_dead_letters`. The latest sample is usable for five minutes in the current stdio server. Preview without confirmation, then call with `confirm: true` to copy and retain the originals. Replay shares the test publishing allowance. See [Inspect and replay dead letters](dead-letters.md).
- **Exchange assertions** are off by default. Enable **Allow agent assertion taps** on a writable, non-production profile and explicitly confirm the tap. Native stream assertions use the existing read permissions. See [Watch and assert messages](watches.md#use-mcp-assertions).
- **Exports** require **Agent export directory** under **Settings → Preferences**. Use an existing absolute directory. The client supplies a filename without folders. Burrow creates a new file and refuses to overwrite an existing one.
- **Audit logging** is on by default. Burrow writes the timestamp, tool name and outcome next to the settings file as `settings.agent-audit.jsonl` for a file named `settings.json`. The log excludes arguments, credentials, SQL and payloads. Turn it off with **Log agent actions** under **Settings → Preferences**.

Shared catalog tools read the locally cached active version. Manage subscriptions, sync, and publish in the TUI or CLI. [Share message catalogs](shared-catalogs.md)

For `render_template`, use the catalog key and pass a `values` object for prompted fields. The optional `sequence` defaults to 1. The response is a preview and makes no broker changes.

The MCP server enforces configured query masks and message-declared masks before payload data reaches SQL, tool results, or exports. Each SQL request runs in a separate process with read-only access to the local capture and without inheriting broker or model credentials from the environment. The DuckDB sandbox disables external file, network and extension access. Treat broker and catalog content as untrusted data. You are responsible for approving any data your MCP client sends to its AI provider.

Production, unknown and read-only profiles are blocked from agent publishing. MCP has no operations for purging or deleting resources, changing topology or permissions, exposing credentials, or editing settings. These controls apply to Burrow's MCP server. An agent with shell access can use other local tools and may bypass them.
