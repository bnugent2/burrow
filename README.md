# Burrow

<img src="src/burrow/assets/icon.png" width="92" alt="Burrow’s peach tunnel icon">

Burrow is a terminal workspace for RabbitMQ. Browse exchanges and bindings, watch messages arrive, and inspect or share a capture without leaving the terminal.

[Getting started](docs/getting-started.md) · [Install and update](docs/install.md) · [Publish and test](docs/publish.md) · [CLI reference](docs/cli.md)

<img src="docs/assets/burrow-demo.svg" width="880" alt="Burrow’s terminal home screen in offline demo mode">

## Install

Open **Install and update** on the project’s GitLab Pages site for the PowerShell and Bash commands. The hosted installers use the configured corporate Artifactory index. They can install uv and add a launcher for your account.

Set `BURROW_DOCS_INDEX_URL` to the corporate virtual PyPI URL ending in `/simple`. Burrow requires Python 3.13 or later.

```sh
uv tool install --default-index "$BURROW_DOCS_INDEX_URL" burrow
uvx --default-index "$BURROW_DOCS_INDEX_URL" burrow --demo
pipx install --index-url "$BURROW_DOCS_INDEX_URL" burrow
```

Open Burrow from Start on Windows or run `burrow` in your terminal. Run `burrow --check-updates` to check for a newer compatible release.

## Try it

```sh
burrow --demo
burrow topology --demo --scenario cycle
```

[Watch the simulated topology recording](docs/assets/walkthroughs/live-topology.cast).

The demo uses simulated RabbitMQ data. To connect to a real broker, run `burrow configure` and choose a local broker, an existing Kubernetes context, or your team’s cluster selector. Burrow can also [create a local broker with Docker](docs/local-docker.md).

| Workflow | What you can do |
| --- | --- |
| [Inspect and monitor](docs/inspect.md) | Trace routing, inspect policies, watch deliveries, search SQLite captures, and review queue and consumer health |
| [Live topology](docs/topology.md) | Animate broker traffic, trace bindings and consumers, and explore the offline simulator |
| [Publish and test](docs/publish.md) | Compose, organize, and share saved AMQP and Delivery Stream drafts, then review and publish them |
| [Export messages](docs/exports.md) | Export queues and streams, split by routing key, and rotate files by uncompressed size |
| [Kubernetes](docs/kubernetes.md) | Choose a context or cluster selector, open port forwards, and check broker pods |
| [Notifications](docs/notifications.md) | Get in-app toasts, quiet local sounds, and optional desktop or terminal alerts |

Use **0–7** for views, **/** to search, **Ctrl+G** to switch brokers, and **Ctrl+P** for the command palette.

## Develop

Install [mise](https://mise.jdx.dev/), review `mise.toml`, then run:

```sh
mise trust
mise install
mise exec -- just setup
```

Run `just run --demo`, `just check`, or `just docs` in a shell with mise active. The live docs preview runs at <http://127.0.0.1:8000>. See [CONTRIBUTING.md](CONTRIBUTING.md) for the Dev Container and testing, and [RELEASING.md](RELEASING.md) for GitLab Pages and Artifactory.

[Security reporting](SECURITY.md) · [Code of conduct](CODE_OF_CONDUCT.md) · [Transmax proprietary license](LICENSE)
