<div align="center">

<a href="#walkthrough">
  <img src="docs/assets/burrow-banner.png" width="100%" alt="Burrow: RabbitMQ in your terminal, built for Transmax developers">
</a>

<br><br>

[![Python 3.15](https://img.shields.io/badge/Python-3.15-1A1C23?style=for-the-badge&logo=python&logoColor=FFB775&labelColor=1A1C23&color=574333)](pyproject.toml)
[![Textual TUI](https://img.shields.io/badge/TUI-Textual-1A1C23?style=for-the-badge&labelColor=1A1C23&color=A0CABA)](src/burrow/app.py)
[![DuckDB SQL](https://img.shields.io/badge/Query-DuckDB%20SQL-1A1C23?style=for-the-badge&logo=duckdb&logoColor=FFB775&labelColor=1A1C23&color=FFB775)](docs/query.md)
[![Platforms](https://img.shields.io/badge/OS-Windows%20%C2%B7%20macOS%20%C2%B7%20Linux-1A1C23?style=for-the-badge&labelColor=1A1C23&color=373943)](docs/install.md)
[![Docs](https://img.shields.io/badge/Docs-Getting%20started-1A1C23?style=for-the-badge&labelColor=1A1C23&color=255F55)](docs/getting-started.md)
[![License Transmax proprietary](https://img.shields.io/badge/License-Transmax%20proprietary-1A1C23?style=for-the-badge&labelColor=1A1C23&color=373943)](LICENSE)

<br>

[Walkthrough](#walkthrough) · [Features](#features) · [Quick start](#quick-start) · [SQL and topology](#sql-and-topology) · [Documentation](#documentation) · [Architecture](#architecture) · [Contributing](#contributing)

</div>

Burrow is Transmax's internal terminal workspace for RabbitMQ. It is built for Windows first and also runs on macOS and Linux, combining a live topology map, message stream inspection, DuckDB SQL queries, Delivery Stream publishing, Kubernetes port forwarding, and batch exports in one TUI.

> [!NOTE]
> AI tools assist with Burrow's development, including code, tests, and documentation.

## Walkthrough

<p align="center">
  <img src="docs/assets/burrow-showcase.gif" width="920" alt="Burrow TUI walkthrough across Home, Live Topology, Stream, Monitor, DuckDB Query, and Publish">
</p>

<div align="center">
  <sub>Recorded from <code>burrow --demo</code> (Ember theme, 128×36 terminal). Try it locally with <code>burrow --demo</code> or <code>burrow topology --demo --scenario cycle</code>.</sub>
</div>

<br>

| View | Key | What it does | Guide |
| :--- | :---: | :--- | :--- |
| Home | <kbd>0</kbd> | Connection summary, quick links, and offline demo status | [Getting started](docs/getting-started.md) |
| Topology | <kbd>1</kbd> | Exchange, queue, and consumer flow, node inspection, and <kbd>t</kbd> path tracing | [Live topology](docs/topology.md) |
| Stream | <kbd>2</kbd> | Tap exchanges or read streams, pause with <kbd>p</kbd>, filter, and decode payloads | [Inspect and monitor](docs/inspect.md) |
| Monitor | <kbd>5</kbd> | Ready and unacked charts, publish/delivery rates, node health, logs, and Prometheus | [Inspect and monitor](docs/inspect.md#monitor-health) |
| Query | <kbd>8</kbd> | Read-only DuckDB SQL over captured JSON payloads with masking | [Query messages](docs/query.md) |
| Publish | <kbd>6</kbd> | Saved AMQP and Delivery Stream catalog, payload editor, and destination review | [Publish and test](docs/publish.md) |

Essential keys: <kbd>0</kbd>–<kbd>8</kbd> switch views · <kbd>/</kbd> searches · <kbd>Ctrl</kbd>+<kbd>G</kbd> switches broker or vhost · <kbd>Ctrl</kbd>+<kbd>P</kbd> opens the command palette · <kbd>Ctrl</kbd>+<kbd>T</kbd> toggles theme · <kbd>p</kbd> pauses · <kbd>f</kbd> follows · <kbd>Esc</kbd> closes dialogs

<details>
<summary>More recordings and offline topology scenarios</summary>

<br>

- Start the topology simulator with any built-in scenario (`fanout`, `topic`, `chain`, `cycle`, `large`):
  ```sh
  burrow topology --demo --scenario cycle
  ```
- Replay the standalone asciinema capture at [docs/assets/walkthroughs/live-topology.cast](docs/assets/walkthroughs/live-topology.cast) with `asciinema play docs/assets/walkthroughs/live-topology.cast`.
- See individual workflow clips in [Getting started](docs/getting-started.md), [Inspect and monitor](docs/inspect.md), [Publish and test](docs/publish.md), and [Export messages](docs/exports.md).

</details>

## Features

<table>
<tr>
<td width="50%" valign="top">

### Live topology and routing
- Renders exchanges, queues, streams, and consumers in left-to-right lanes with live rate bars and estimated edge traffic.
- Traces upstream, downstream, or both delivery paths with <kbd>t</kbd> and marks queues above critical ready or unacked thresholds.
- Checks expected routing destinations, inspects policies, and compares saved virtual-host snapshots.
- Supports `--ascii`, `--no-animation` / `BURROW_REDUCE_MOTION=1`, and a compact tree view below `100×30`.

</td>
<td width="50%" valign="top">

### DuckDB SQL workbench
- Queries saved SQLite sessions, explicit queue snapshots (up to 100 ready messages), or live RabbitMQ native streams.
- Exposes `payload_json`, `headers`, and `properties` columns for DuckDB JSON Pointer queries (`->>`).
- Includes schema-aware field autocomplete (<kbd>Ctrl</kbd>+<kbd>Space</kbd>), live syntax and path checks (<kbd>F9</kbd>/<kbd>F8</kbd>), formatting, tabs, and query plans.
- Builds filtered, grouped queries with keyboard forms and shows the generated SQL. [Query Builder](docs/query.md#build-a-query-without-sql)
- Runs in a sandbox with external file and network access disabled, configurable `query_mask_rules`, and CSV export.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### Stream, sessions, and exports
- Taps exchanges with temporary queues, watches explicit bindings, or reads native RabbitMQ streams from an offset or timestamp.
- Decodes UTF-8 JSON and text, raw hex, and Protobuf payloads (with the `[proto]` extra and a local descriptor map), and lets you bookmark or republish copies.
- Saves captures to SQLite (`--database PATH`) for search and local replay without reconnecting to the broker.
- Exports queues or streams to JSON, gzip, or ZIP with routing-key splitting, uncompressed file-size rotation, and headless `--plan` runs.

</td>
<td width="50%" valign="top">

### Publish and Delivery Stream
- Provides AMQP and Data Platform Delivery Stream composers (`NextGen JSON`, `HDS data (LSJ/JSON)`, `HDS schema`, and `Audit log`).
- Supports gzip compression, low-latency and legacy version headers, batch record splitting, publish rate caps, and run limits.
- Keeps reusable drafts in a local SQLite catalog (`.messages.sqlite3`) with group filtering and versioned JSON import and export.
- Requires explicit destination review before every send, prompts again for production clusters, and honors read-only profiles.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### Kubernetes and local Docker
- Discovers RabbitMQ services through `kubectl` contexts, plus built-in Plato (`--lz1` / `--lz2`) and `tmx-cluster` selectors.
- Forwards AMQP and Management ports to loopback, keeps TLS hostname verification intact, and passes Secret credentials to child processes (`burrow tunnel --exec`).
- Creates a persistent local RabbitMQ container with Management and Streams enabled via `burrow local create`.

</td>
<td width="50%" valign="top">

### Monitoring, logs, and alerts
- Charts queue depth, publish/delivery rates, node memory and disk alarms, consumers, connections, Kubernetes pods, and Delivery Stream stats.
- Graphs 15m to 24h Prometheus history and tails live or previous logs from Kubernetes pods or local Docker containers.
- Sends alerts through in-app toasts, synthesized terminal sounds, OSC (`9`/`777`/`99`) popups, and optional desktop notifications (`[desktop]`).

</td>
</tr>
</table>

## Quick start

### 1. Try the offline demo

```sh
burrow --demo
```

Or open the topology simulator directly:

```sh
burrow topology --demo --scenario cycle
```

### 2. Install Burrow

Burrow requires Python 3.15. Connect to the Transmax network or VPN, open **Install and update** on the project's GitLab Pages site, and run the PowerShell or Bash command. The installer uses the corporate Artifactory index, can install `uv`, and adds the `burrow` launcher.

<details>
<summary>Manual installation with uv or pipx (plus optional extras)</summary>

<br>

PowerShell (Windows):

```powershell
$IndexUrl = "https://artifactory.corp.itsq.com.au:443/artifactory/api/pypi/data-platform-python-virtual/simple"
uv tool install --default-index $IndexUrl burrow
# Optional extras (Protobuf decoding, Zstandard payloads, native desktop alerts):
# uv tool install --default-index $IndexUrl "burrow[proto,zstd,desktop]"
# Or with pipx:
# pipx install --index-url $IndexUrl burrow
```

Bash (macOS / Linux):

```bash
INDEX_URL="https://artifactory.corp.itsq.com.au:443/artifactory/api/pypi/data-platform-python-virtual/simple"
uv tool install --default-index "$INDEX_URL" burrow
# Optional extras (Protobuf decoding, Zstandard payloads, native desktop alerts):
# uv tool install --default-index "$INDEX_URL" "burrow[proto,zstd,desktop]"
# Or with pipx:
# pipx install --index-url "$INDEX_URL" burrow
```

Check for compatible updates with:

```sh
burrow --check-updates
```

See [Install and update](docs/install.md) for more options.

</details>

### 3. Connect to a broker

```sh
burrow configure
```

Pick Local RabbitMQ, a Kubernetes context (or Plato / `tmx-cluster`), or create a local Docker broker:

```sh
burrow local create
```

Headless commands for tunnels, export plans, and notification checks:

```sh
burrow --profile dev --kubernetes                    # Open TUI via Kubernetes profile
burrow tunnel --profile dev --forward both           # Forward AMQP and Management ports only
burrow --plan ./dump/export-plan.json --inspect      # Preview export plan targets
burrow --plan ./dump/export-plan.json --yes          # Run a saved export plan
burrow notify-test --event done                      # Test sound and notification channels
```

## SQL and topology

### Query captured messages with DuckDB SQL (<kbd>8</kbd>)

Run read-only SQL over a saved session, a queue snapshot, or a live native stream buffer (`10,000` messages / `~100 MiB` default):

```sql
SELECT message_id,
       timestamp,
       routing_key,
       payload_json->>'$.customer.region' AS region,
       CAST(payload_json->>'$.total' AS DOUBLE) AS total
FROM messages
WHERE routing_key = 'order.created'
  AND payload_json->>'$.customer.region' = 'AU'
ORDER BY timestamp DESC;
```

`messages` provides `message_id`, `timestamp`, `source`, `vhost`, `exchange`, `routing_key`, `stream_offset`, `redelivered`, `properties`, `headers`, `payload_size`, `decoded_text`, `payload_json`, and `decode_status`. Set `query_mask_rules` under **Settings → Preferences** to redact sensitive JSON paths or headers before results and autocomplete samples appear.

### Live topology controls (<kbd>1</kbd>)

| Key or gesture | Action |
| :--- | :--- |
| Click / <kbd>Enter</kbd> | Preview a node and open its rates, depth, and bindings inspector |
| Drag / Arrow keys | Pan the canvas, or move between nearby nodes when selected |
| Wheel / <kbd>+</kbd> / <kbd>-</kbd> / <kbd>f</kbd> | Zoom around the pointer or fit the graph |
| <kbd>/</kbd> then <kbd>Enter</kbd> | Fuzzy-find an exchange, queue, or consumer and jump to it |
| <kbd>t</kbd> / <kbd>Esc</kbd> | Cycle upstream, downstream, and both trace paths, or clear selection |
| <kbd>v</kbd> / <kbd>a</kbd> / <kbd>c</kbd> | Switch virtual hosts, show active nodes only, or expand and collapse clusters |
| <kbd>Space</kbd> / <kbd>[</kbd> / <kbd>]</kbd> | Pause particle motion or change playback speed |
| <kbd>g</kbd> / <kbd>m</kbd> / <kbd>l</kbd> / <kbd>?</kbd> | Toggle graph/list view, minimap, legend, or map help |

## Documentation

| Topic | Covers | Guide |
| :--- | :--- | :--- |
| Start here | First launch, demo mode, themes, and profile setup | [Getting started](docs/getting-started.md) |
| Installation | GitLab Pages installers, `uv`/`pipx`, extras, and upgrades | [Install and update](docs/install.md) |
| Topology map | Live traffic view, rate attribution, and terminal flags | [Live topology](docs/topology.md) |
| Inspect and monitor | Taps, streams, health charts, Prometheus history, and pod/Docker logs | [Inspect and monitor](docs/inspect.md) |
| SQL workbench | DuckDB schema, autocomplete, diagnostics, tabs, and masking rules | [Query messages](docs/query.md) |
| Agent integration | Local MCP setup, broker investigation, masked SQL, and opt-in test publishing | [Connect an agent](docs/agents.md) |
| Watches and assertions | Capture notifications and headless checks over streams or approved exchange taps | [Watch and assert messages](docs/watches.md) |
| Publish and test | AMQP composer, Delivery Stream formats/pacing, and local message catalog | [Publish and test](docs/publish.md) |
| Batch exports | File rotation, routing-key splits, and headless `--plan` runs | [Export messages](docs/exports.md) |
| Kubernetes | `kubectl`, Plato, `tmx-cluster`, port forwarding, and Secret credentials | [Kubernetes](docs/kubernetes.md) |
| Local Docker | Creating and managing a local RabbitMQ broker with Streams | [Local Docker broker](docs/local-docker.md) |
| Notifications | Toasts, synthesized sounds, OSC terminal popups, and desktop alerts | [Notifications](docs/notifications.md) |
| Configuration | Settings file paths, environment variables, and appearance detection | [Configuration](docs/configuration.md) |
| CLI reference | Subcommands, flags, and shortcuts | [CLI reference](docs/cli.md) |
| Troubleshooting | Connection, terminal rendering, and permission diagnostics | [Troubleshooting](docs/troubleshooting.md) |

## Architecture

Burrow keeps its Textual UI separate from plain Python domain, broker, and SQL modules, enforced by `import-linter` contracts in [pyproject.toml](pyproject.toml):

| Layer | Modules | Role |
| :--- | :--- | :--- |
| TUI and screens | `src/burrow/app.py`, `app.tcss`, `screens/`, `ui/`, and each feature package's `view.py` | Textual views, dialogs, keybindings, themes (`ember`, `porcelain`, and others), and Pilot tests |
| Domain and SQL core | `core/` (`models`, `history`, `decoding`, `masking`, `exports`), `query/engine.py`, `publish/delivery_stream.py`, `catalog/store.py` | Message models, SQLite storage, payload decoding/masking, sandboxed DuckDB queries, and export rotation |
| Live topology core | `src/burrow/live_topology/` (`api.py`, `layout.py`, `model.py`, `render.py`, `simulator.py`, `surface.py`) | Textual-free graph layout, rate attribution, simulation, and raster rendering driven by an injected clock |
| Broker and infrastructure | `broker/` (`client`, `kube`, `local_broker`, `prometheus`, `broker_logs`) | RabbitMQ AMQP/Management clients, `kubectl` tunnels and discovery, Docker lifecycle, and metric/log readers |
| Notifications | `src/burrow/notifications/` | Async event routing (`done`, `error`, `attention`, `info`) for toasts, audio, OSC, and desktop alerts |

## Contributing

Burrow requires Python 3.15 (the only version CI tests). Install [mise](https://mise.jdx.dev/), review and trust `mise.toml`, then set up the workspace:

```sh
mise trust
mise install
mise exec -- just setup
```

Common developer commands:

| Task | Command |
| :--- | :--- |
| Run all checks (lint, format, types, deptry, import-linter, tests, doctests, sounds, docs) | `just check` |
| Run unit and Pilot interaction tests | `just test` |
| Run live RabbitMQ integration tests via Docker Compose | `just services-up && just test-integration` |
| Start Textual developer mode (`textual console` in another terminal) | `just dev` |
| Build or serve the Zensical docs site | `just docs-build` or `just docs` |
| Regenerate deterministic demo or snapshot files | `just demo` or `just snapshots-update` |

Use [Conventional Commit](CONTRIBUTING.md#merge-requests) subjects and read [CONTRIBUTING.md](CONTRIBUTING.md) and [RELEASING.md](RELEASING.md) before opening a merge request.

> [!IMPORTANT]
> Captures, message catalogs, saved query drafts, and exports can contain internal payloads or headers. Keep them and your broker credentials private.

<div align="center">

Built for Transmax developers · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [Proprietary license](LICENSE)

</div>
