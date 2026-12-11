# Command-line reference

| Command | What it does |
| --- | --- |
| `burrow` | Open the TUI |
| `burrow --demo` | Run with a simulated broker |
| `burrow topology` | Open the read-only live topology map |
| `burrow topology --demo --scenario cycle` | Open the [offline topology demo](topology.md) |
| `burrow configure` | Reopen the setup wizard |
| `burrow local create` | Provision RabbitMQ with Docker and save a connection profile |
| `burrow local status\|start\|stop\|restart` | Manage an existing broker created by Burrow |
| `burrow --profile NAME --kubernetes` | Open the TUI with a saved Kubernetes profile |
| `burrow --database PATH` | Save captures to a local SQLite database |
| `burrow tunnel --profile NAME --forward both` | Forward ports without opening the TUI |
| `burrow credentials --profile NAME --show` | Explicitly print the configured Kubernetes Secret credentials |
| `burrow --plan PATH --inspect` | Inspect the targets in an export plan |
| `burrow --plan PATH --yes` | Run a saved export plan |
| `burrow --check-updates` | Check the configured package index |
| `burrow --help` / `burrow --version` | Show available flags or the installed version |

## TUI shortcuts

| Key | Action |
| --- | --- |
| ++0++–++7++ | Home, Topology, Stream, Sessions, Exports, Monitor, Publish, Settings |
| ++ctrl+p++ | Open the command palette |
| ++ctrl+g++ | Switch broker or virtual host |
| ++slash++ | Focus search |
| ++p++ / ++f++ | Pause or resume, or toggle follow in Stream |
| ++escape++ | Close a dialog |

## Test notification channels

```sh
burrow notify-test --event done
burrow notify-test --quiet --event error
```

Run `notify-test` to exercise the configured channels without connecting to a broker. Supported events are `done`, `error`, `attention`, and `info`. Use `--quiet` for the visual channel only, or `--no-sound` and `--no-desktop-notify` to mute individual channels. See [Notifications](notifications.md) for configuration and platform support.
