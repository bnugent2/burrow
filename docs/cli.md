# Command-line reference

Run `burrow --help` for examples, the command list, and all launch flags grouped by task.
Run `burrow COMMAND --help` for that command's options. For nested commands, include the
full name.

```sh
burrow topology --help
burrow local create --help
burrow catalog sync --help
burrow agents setup --help
```

Terminal help uses the Burrow banner on the main help and compact, coloured headings.
Redirecting help to a file produces plain text. Set `NO_COLOR=1` to turn off colour in a terminal.

## Commands

| Command | What it does |
| --- | --- |
| `burrow` | Open the TUI |
| `burrow --demo` | Run with a simulated broker |
| `burrow topology` | Open the read-only live topology map |
| `burrow topology --demo --scenario cycle` | Open the [offline topology demo](topology.md) |
| `burrow configure` | Reopen the setup wizard |
| `burrow agents setup` | Preview and register [Burrow's MCP server](agents.md) with installed clients |
| `burrow mcp` | Run the local stdio server using saved profiles |
| `burrow mcp --demo` | Run the stdio server with a simulated broker |
| `burrow expect` | [Wait for matching deliveries](watches.md#wait-for-a-match-in-a-script) and return a headless assertion result |
| `burrow catalog --help` | List commands to subscribe, sync, validate, or release a [shared catalog](shared-catalogs.md) |
| `burrow local create` | Provision RabbitMQ with Docker and save a connection profile |
| `burrow local status\|start\|stop\|restart` | Manage an existing broker created by Burrow |
| `burrow local credentials --name NAME --show` | Print credentials for a [managed local broker](local-docker.md#use-the-cli) |
| `burrow --profile NAME --kubernetes` | Open the TUI with a saved Kubernetes profile |
| `burrow --database PATH` | Save captures to a local SQLite database |
| `burrow tunnel --profile NAME --forward both` | Forward ports without opening the TUI |
| `burrow credentials --profile NAME --show` | Explicitly print the configured Kubernetes Secret credentials |
| `burrow --plan PATH --inspect` | Inspect the targets in an export plan |
| `burrow --plan PATH --yes` | Run a saved export plan |
| `burrow --check-updates` | Check the configured package index |
| `burrow --icon-path` | Print the path to the bundled Burrow icon |
| `burrow notify-test --event done` | Test a [notification event](#test-notification-channels) without a broker |
| `burrow --help` / `burrow --version` | Show available flags or the installed version |

## Launch options

| Option | When to use it |
| --- | --- |
| `--demo`, `--profile NAME`, `--kubernetes`, `--database PATH` | Use a simulated broker or a saved profile, forward broker ports, or choose a local capture database. |
| `--theme NAME` | Choose the theme for this run. `burrow --help` lists the available names. |
| `--config PATH` | Use another settings file. For `local` and `catalog`, put the option before the nested command. |
| `--quiet`, `--no-sound`, `--no-desktop-notify` | Mute external notifications, notification sounds, or desktop notifications respectively. |
| `--ascii`, `--no-animation`, `--debug-hud` | Use ASCII map glyphs, disable map animation, or display map frame statistics. |
| `--scenario NAME` | Choose a simulator scenario with `burrow topology --demo`. |
| `--event EVENT` | Choose the event for `burrow notify-test`. |
| `--plan PATH`, `--inspect`, `--yes` | Load an export plan, preview its targets, or confirm the run and its requeue effects. |

Use a subcommand's own help for flags on `catalog`, `expect`, `local`, `mcp`, `agents setup`, `tunnel`, and `credentials`.

## TUI shortcuts

| Key | Action |
| --- | --- |
| ++0++–++7++ | Home, Topology, Stream, Sessions, Exports, Monitor, Publish, Settings |
| ++8++ | Query |
| ++ctrl+p++ | Open the command palette |
| ++ctrl+g++ | Switch broker or virtual host |
| ++slash++ | Focus search |
| ++p++ / ++f++ | Pause the Stream inspector or toggle follow |
| ++escape++ | Close a dialog |

## Test notification channels

```sh
burrow notify-test --event done
burrow notify-test --quiet --event error
```

Run `notify-test` to exercise the configured channels without connecting to a broker. Supported events are `done`, `error`, `attention`, and `info`. Use `--quiet` for the visual channel only, or `--no-sound` and `--no-desktop-notify` to mute individual channels. See [Notifications](notifications.md) for configuration and platform support.
