<div align="center">

<a href="#see-burrow-in-action">
  <img src="docs/assets/burrow-banner.png" width="100%" alt="Burrow — RabbitMQ in your terminal, built for Transmax developers">
</a>

<br><br>

[![Python 3.13+](https://img.shields.io/badge/Python-3.13%2B-1A1C23?style=for-the-badge&logo=python&logoColor=FFB775&labelColor=1A1C23&color=574333)](pyproject.toml)
[![Textual TUI](https://img.shields.io/badge/TUI-Textual-1A1C23?style=for-the-badge&labelColor=1A1C23&color=A0CABA)](src/burrow/app.py)
[![DuckDB SQL](https://img.shields.io/badge/Query-DuckDB%20SQL-1A1C23?style=for-the-badge&logo=duckdb&logoColor=FFB775&labelColor=1A1C23&color=FFB775)](docs/query.md)
[![Platforms](https://img.shields.io/badge/OS-Windows%20%C2%B7%20macOS%20%C2%B7%20Linux-1A1C23?style=for-the-badge&labelColor=1A1C23&color=373943)](docs/install.md)
[![Docs](https://img.shields.io/badge/Docs-Getting%20started-1A1C23?style=for-the-badge&labelColor=1A1C23&color=255F55)](docs/getting-started.md)
[![License Transmax proprietary](https://img.shields.io/badge/License-Transmax%20proprietary-1A1C23?style=for-the-badge&labelColor=1A1C23&color=373943)](LICENSE)

<br>

[See it in action](#see-burrow-in-action) · [Capabilities](#capabilities) · [Quick start](#quick-start) · [SQL & topology](#sql--topology-examples) · [Docs](#documentation) · [Architecture](#architecture) · [Contributing](#contributing)

</div>

---

**Burrow** is Transmax’s internal terminal workspace for exploring, testing, monitoring, and debugging **RabbitMQ**. Designed for Windows first (with full macOS and Linux support), it brings live topology graphs, real-time message inspection, DuckDB SQL querying, Delivery Stream publishing, Kubernetes port-forwarding, and batch exports into a single keyboard-driven TUI.

> [!NOTE]
> **AI-assisted development:** AI tools assist with Burrow’s development, including code, tests, and documentation.

---

## See Burrow in action

<p align="center">
  <img src="docs/assets/burrow-showcase.gif" width="920" alt="Captured TUI walkthrough of Burrow moving through Home, Live Topology, Stream, Monitor, DuckDB Query, and Publish">
</p>

<div align="center">
  <sub>Captured directly from <code>burrow --demo</code> (Ember theme, 128×36 terminal) · Try it locally with <code>burrow --demo</code> or <code>burrow topology --demo --scenario cycle</code></sub>
</div>

<br>

| View | Key | What it shows in the walkthrough | Guide |
| :--- | :---: | :--- | :--- |
| **Home** | <kbd>0</kbd> | Connection summary, quick-launch cards, and offline demo readiness | [Getting started](docs/getting-started.md) |
| **Topology** | <kbd>1</kbd> | Live exchange → queue → consumer flow, node inspection, and <kbd>t</kbd> path tracing | [Live topology](docs/topology.md) |
| **Stream** | <kbd>2</kbd> | Tap exchanges or read streams, pause with <kbd>p</kbd>, filter, and decode JSON/headers | [Inspect & monitor](docs/inspect.md) |
| **Monitor** | <kbd>5</kbd> | Ready/unacked sparklines, publish & delivery rates, node health, logs, and Prometheus | [Inspect & monitor](docs/inspect.md#monitor-health) |
| **Query** | <kbd>8</kbd> | Sandboxed DuckDB SQL over captured JSON payloads with masking and instant grids | [Query messages](docs/query.md) |
| **Publish** | <kbd>6</kbd> | Reusable AMQP & Delivery Stream catalog, payload editor, and explicit review prompt | [Publish & test](docs/publish.md) |

**Essential shortcuts:** <kbd>0</kbd>–<kbd>8</kbd> switch views · <kbd>/</kbd> searches · <kbd>Ctrl</kbd>+<kbd>G</kbd> switches broker or vhost · <kbd>Ctrl</kbd>+<kbd>P</kbd> opens the command palette · <kbd>Ctrl</kbd>+<kbd>T</kbd> toggles theme · <kbd>p</kbd> pauses · <kbd>f</kbd> follows · <kbd>Esc</kbd> closes dialogs

<details>
<summary><strong>Explore more recordings &amp; offline topology scenarios</strong></summary>

<br>

- Launch the interactive topology simulator with any built-in traffic pattern (`fanout`, `topic`, `chain`, `cycle`, `large`):
  ```sh
  burrow topology --demo --scenario cycle
  ```
- Replay the standalone asciinema topology capture at [docs/assets/walkthroughs/live-topology.cast](docs/assets/walkthroughs/live-topology.cast) with `asciinema play docs/assets/walkthroughs/live-topology.cast`.
- Browse targeted workflow walkthroughs inside [Getting started](docs/getting-started.md), [Inspect & monitor](docs/inspect.md), [Publish & test](docs/publish.md), and [Export messages](docs/exports.md).

</details>

---

## Capabilities

<table>
<tr>
<td width="50%" valign="top">

### Live Topology & Routing
- **Visual flow map** renders exchanges, queues/streams, and consumers in left-to-right lanes with live rate bars and estimated edge traffic.
- **Interactive tracing** with <kbd>t</kbd> highlights upstream, downstream, or both delivery paths and flags critical ready/unacked backlogs.
- **Routing diagnostics & policies** trace expected destinations and compare virtual-host topology snapshots.
- **Terminal-friendly modes** include `--ascii`, `--no-animation` / `BURROW_REDUCE_MOTION=1`, and automatic compact tree fallback below `100×30`.

</td>
<td width="50%" valign="top">

### DuckDB SQL Workbench
- **Query any capture** across saved SQLite sessions, explicit queue snapshots (up to 100 ready messages), or live RabbitMQ native streams.
- **First-class JSON querying** via `payload_json`, `headers`, and `properties` columns using DuckDB JSON Pointer operators (`->>`).
- **Smart SQL editor** with schema-aware field autocomplete (<kbd>Ctrl</kbd>+<kbd>Space</kbd>), live syntax/path diagnostics (<kbd>F9</kbd>/<kbd>F8</kbd>), formatting, tabs, and unoptimised query plans.
- **Safe & sandboxed** execution with external file/network access disabled, configurable `query_mask_rules`, and CSV export.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### Live Stream, Sessions & Exports
- **Tap exchanges** with temporary queues for live routed traffic, watch explicit bindings, or read native RabbitMQ streams from any offset/timestamp.
- **Inspect & decode** UTF-8 JSON/text, raw hex, and Protobuf payloads (via `[proto]` extra + local descriptor map), plus bookmark or republish copies.
- **SQLite session replay** persists captures locally (`--database PATH`) for full-text/filter search and local replay without re-hitting a broker.
- **Batch exports** write JSON, gzip, or ZIP archives with routing-key splitting, uncompressed file-size rotation, and headless `--plan` execution.

</td>
<td width="50%" valign="top">

### Publish & Delivery Stream
- **AMQP & Data Platform Delivery Stream** composers in one workspace, supporting `NextGen JSON`, `HDS data (LSJ/JSON)`, `HDS schema`, and `Audit log`.
- **Delivery Stream controls** for gzip compression, low-latency and legacy version headers, batch record splitting, publish rate caps, and run limits.
- **Local message catalog** stores reusable drafts in SQLite (`.messages.sqlite3`) with group filtering and versioned JSON import/export.
- **Safety first:** explicit destination review before every send, extra confirmation on production-flagged clusters, and read-only profile locks.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### Kubernetes & Local Docker
- **Zero-hassle Kubernetes** discovery via `kubectl` contexts, plus built-in **Plato** (`--lz1` / `--lz2`) and **tmx-cluster** selectors.
- **Managed tunnels** forward AMQP and Management ports to loopback, keep TLS hostname verification intact, and inject Secret credentials (`burrow tunnel --exec`).
- **One-command local RabbitMQ** (`burrow local create`) provisions a Docker container with Management and Streams plugins enabled.

</td>
<td width="50%" valign="top">

### Monitoring, Logs & Alerts
- **Broker health & drilldowns** for queues (including drain-time estimates), consumers, nodes, connections, Kubernetes pods, and Delivery Stream stats.
- **Prometheus & logs** chart 15m–24h range metrics and tail live or previous logs from Kubernetes pods or local Docker containers.
- **Multi-channel alerts** combine in-app toasts, synthesized terminal sounds, OSC (`9`/`777`/`99`) terminal popups, and optional desktop notifications (`[desktop]`).

</td>
</tr>
</table>

---

## Quick start

### 1. Try the offline demo (no broker needed)

```sh
burrow --demo
```

Or launch straight into the animated topology simulator:

```sh
burrow topology --demo --scenario cycle
```

### 2. Install Burrow

Burrow requires **Python 3.13 or later**. Connect to the Transmax network or VPN, then open **Install and update** on the project’s **GitLab Pages** site and run the PowerShell or Bash command. The corporate installer configures the Artifactory index, can install `uv`, and sets up the `burrow` launcher.

<details>
<summary><strong>Manual installation with uv or pipx (plus optional extras)</strong></summary>

<br>

Replace `<corporate-virtual-pypi-url>` with the Transmax Artifactory virtual PyPI URL ending in `/simple`.

**PowerShell (Windows):**

```powershell
$env:BURROW_DOCS_INDEX_URL = "<corporate-virtual-pypi-url>/simple"
uv tool install --default-index $env:BURROW_DOCS_INDEX_URL burrow
# Optional extras (Protobuf decoding, Zstandard payloads, native desktop alerts):
# uv tool install --default-index $env:BURROW_DOCS_INDEX_URL "burrow[proto,zstd,desktop]"
# Or with pipx:
# pipx install --index-url $env:BURROW_DOCS_INDEX_URL burrow
```

**Bash (macOS / Linux):**

```bash
export BURROW_DOCS_INDEX_URL="<corporate-virtual-pypi-url>/simple"
uv tool install --default-index "$BURROW_DOCS_INDEX_URL" burrow
# Optional extras (Protobuf decoding, Zstandard payloads, native desktop alerts):
# uv tool install --default-index "$BURROW_DOCS_INDEX_URL" "burrow[proto,zstd,desktop]"
# Or with pipx:
# pipx install --index-url "$BURROW_DOCS_INDEX_URL" burrow
```

Check for compatible updates anytime with:

```sh
burrow --check-updates
```

See [Install and update](docs/install.md) for full details.

</details>

### 3. Connect to a broker

```sh
burrow configure
```

Choose **Local RabbitMQ**, an existing **Kubernetes** context (or your team’s **Plato** / **tmx-cluster** selector), or spin up a persistent local broker with Docker:

```sh
burrow local create
```

For headless workflows, port-forwarding, and saved export plans:

```sh
burrow --profile dev --kubernetes                    # Open TUI via Kubernetes profile
burrow tunnel --profile dev --forward both           # Forward AMQP + Management ports only
burrow --plan ./dump/export-plan.json --inspect      # Preview export plan targets
burrow --plan ./dump/export-plan.json --yes          # Execute saved export plan
burrow notify-test --event done                      # Test sound & notification channels
```

---

## SQL & topology examples

### Query captured messages with DuckDB SQL (<kbd>8</kbd>)

Run read-only SQL over a **Saved session**, a **Queue snapshot**, or a live **Native stream** buffer (`10,000` messages / `~100 MiB` default):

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

- **Schema & masking:** `messages` exposes `message_id`, `timestamp`, `source`, `vhost`, `exchange`, `routing_key`, `stream_offset`, `redelivered`, `properties`, `headers`, `payload_size`, `decoded_text`, `payload_json`, and `decode_status`. Configure `query_mask_rules` in **Settings → Preferences** to redact sensitive JSON paths or headers before results and autocomplete samples are displayed.

### Live topology controls (<kbd>1</kbd>)

| Key / Gesture | Action |
| :--- | :--- |
| Click / <kbd>Enter</kbd> | Preview node and open the rates, depth & bindings inspector |
| Drag / Arrow keys | Pan the canvas (or step between nearby nodes when selected) |
| Wheel / <kbd>+</kbd> / <kbd>-</kbd> / <kbd>f</kbd> | Zoom around pointer or fit the full graph |
| <kbd>/</kbd> then <kbd>Enter</kbd> | Fuzzy-find any exchange, queue, or consumer and jump to it |
| <kbd>t</kbd> / <kbd>Esc</kbd> | Cycle upstream / downstream / both trace paths, or clear selection |
| <kbd>v</kbd> / <kbd>a</kbd> / <kbd>c</kbd> | Switch virtual hosts, toggle active-only nodes, or expand/collapse clusters |
| <kbd>Space</kbd> / <kbd>[</kbd> / <kbd>]</kbd> | Pause particle animation or adjust playback speed |
| <kbd>g</kbd> / <kbd>m</kbd> / <kbd>l</kbd> / <kbd>?</kbd> | Toggle graph/list view, minimap, legend, or map help |

---

## Documentation

| Workflow / Reference | What you’ll find | Guide |
| :--- | :--- | :--- |
| **Start here** | First launch, demo mode, themes, and profile setup | [Getting started](docs/getting-started.md) |
| **Installation** | GitLab Pages installers, `uv`/`pipx`, extras, and upgrades | [Install and update](docs/install.md) |
| **Topology map** | Live traffic visualization, rate attribution, and terminal flags | [Live topology](docs/topology.md) |
| **Inspect & monitor** | Taps, streams, health charts, Prometheus history, and pod/Docker logs | [Inspect and monitor](docs/inspect.md) |
| **SQL workbench** | DuckDB schema, autocomplete, diagnostics, tabs, and masking rules | [Query messages](docs/query.md) |
| **Publish & test** | AMQP composer, Delivery Stream formats/pacing, and local message catalog | [Publish and test](docs/publish.md) |
| **Batch exports** | File rotation, routing-key splits, and headless `--plan` execution | [Export messages](docs/exports.md) |
| **Kubernetes** | `kubectl`, Plato, `tmx-cluster`, port-forwarding, and Secret credentials | [Kubernetes](docs/kubernetes.md) |
| **Local Docker** | Provisioning and managing a local RabbitMQ broker with Streams | [Local Docker broker](docs/local-docker.md) |
| **Notifications** | Toasts, synthesized sounds, OSC terminal popups, and desktop alerts | [Notifications](docs/notifications.md) |
| **Configuration** | Settings file paths, environment variables, and appearance detection | [Configuration](docs/configuration.md) |
| **CLI reference** | Every subcommand, flag, and shortcut | [CLI reference](docs/cli.md) |
| **Troubleshooting** | Connection, terminal rendering, and permission diagnostics | [Troubleshooting](docs/troubleshooting.md) |

---

## Architecture

Burrow separates its Textual TUI from pure-Python domain, broker, and SQL modules (enforced via `import-linter` contracts in [pyproject.toml](pyproject.toml)):

| Layer | Modules | Responsibility |
| :--- | :--- | :--- |
| **TUI & Screens** | `src/burrow/app.py`, `app.tcss`, `*_view.py`, `stream.py`, `sessions.py`, `monitoring.py`, `publish_workspace.py` | Textual views, modals, keybindings, themes (`ember`, `porcelain`, etc.), and Pilot-tested interactions |
| **Pure-Python Core** | `models.py`, `history.py`, `decoding.py`, `delivery_stream.py`, `query.py`, `masking.py`, `catalog.py`, `exports.py` | Message models, SQLite persistence, payload decoding/masking, sandboxed DuckDB execution, and export rotation |
| **Live Topology Core** | `src/burrow/live_topology/` (`api.py`, `layout.py`, `model.py`, `render.py`, `simulator.py`, `surface.py`) | Textual-free graph layout, rate attribution, traffic simulation, and raster rendering driven by an injected clock |
| **Broker & Infra** | `broker.py`, `kube.py`, `local_broker.py`, `prometheus.py`, `broker_logs.py` | RabbitMQ AMQP/Management clients, `kubectl` tunnels & discovery, Docker broker lifecycle, and metric/log readers |
| **Notifications** | `src/burrow/notifications/` | Async event routing (`done`, `error`, `attention`, `info`) across toasts, synthesized audio, OSC, and desktop backends |

---

## Contributing

Burrow supports **Python 3.13+** (CI validates `3.13`, `3.14`, and `3.15`). Install [mise](https://mise.jdx.dev/), review and trust `mise.toml`, then bootstrap the workspace:

```sh
mise trust
mise install
mise exec -- just setup
```

Common developer commands:

| Task | Command |
| :--- | :--- |
| Run full quality gate (lint, format, types, deptry, import-linter, tests, doctests, sounds, docs) | `just check` |
| Run unit & Pilot interaction tests | `just test` |
| Run live RabbitMQ integration tests via Docker Compose | `just services-up && just test-integration` |
| Launch Textual developer mode (`textual console` in another terminal) | `just dev` |
| Build or live-serve the Zensical documentation site | `just docs-build` or `just docs` |
| Regenerate deterministic demo / snapshot outputs | `just demo` / `just snapshots-update` |

Please use [Conventional Commit](CONTRIBUTING.md#merge-requests) subjects and review [CONTRIBUTING.md](CONTRIBUTING.md) and [RELEASING.md](RELEASING.md) before opening a merge request.

---

> [!IMPORTANT]
> Captures, message catalogs, saved query drafts, and exports can contain internal payloads or headers. Keep them—and your broker credentials—private.

<div align="center">

Built for **Transmax** developers · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [Proprietary license](LICENSE)

</div>
