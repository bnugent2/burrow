# Configuration

Use the **Settings** tab to save connection profiles or set preferences. Press ++f1++ on a field for its default and allowed values. Run `burrow configure` to reopen first-run setup.

Set **Watch notification cooldown** under **Preferences**. An agent exchange tap requires **Allow agent assertion taps** under the profile's **Connection** settings. See [Watch and assert messages](watches.md).

Under **Connection**, profiles can opt in to agent queue snapshots and test publishing. Under **Preferences**, set the agent export directory or change local agent audit logging. See [Connect an agent](agents.md) for permission checks and data limits.

## Files and overrides

The settings path depends on the platform.

| Platform | Settings |
| --- | --- |
| Linux | `$XDG_CONFIG_HOME/burrow/settings.json` or `~/.config/burrow/settings.json` |
| macOS | `~/Library/Application Support/burrow/settings.json` |
| Windows | `%APPDATA%\burrow\settings.json` |

An existing macOS file in `~/.config/burrow/settings.json` still works. Use `--config PATH` to load an alternate file and `--database PATH` to enable SQLite capture for a run. SQLite capture search requires FTS5.

Burrow keeps local drafts, cached catalogs, saved queries, and query tabs next to the settings file. For `settings.json`, the filenames are `settings.messages.sqlite3`, `settings.remote-catalogs.sqlite3`, `settings.queries.json`, and `settings.query-tabs.json`. The capture database uses the path you choose. Keep the settings, databases, and query files private if they hold credentials, payloads, or sensitive filter text.

## Production confirmations

**Broker environment** defaults to **Auto**. Burrow checks the reported cluster name and
connection hints. A production name always uses production confirmations. Recognised
development, test and staging names and Burrow-managed Docker brokers use ordinary
confirmations. Unclassified connections use production confirmations. Set a profile to
**Production** or **Non-production** when you already know the environment.

## Connection environment

| Variable | Purpose |
| --- | --- |
| `RABBITMQ_AMQP_URL` | AMQP URL and virtual host for the default connection |
| `RABBITMQ_MANAGEMENT_URL` | Management URL |
| `RABBITMQ_USER` | Management username and username for the default AMQP URL |
| `RABBITMQ_PASSWORD` | Management password and password for the default AMQP URL |

## Other environment overrides

| Variable | Purpose |
| --- | --- |
| `BURROW_UPDATE_INDEX` | Override package index for update checks |
| `BURROW_NOTIFY=0` | Mute external notification channels |
| `BURROW_NO_SOUND=1` | Mute notification sounds |
| `BURROW_REDUCE_MOTION=1` | Open the live map without moving particles |
| `COLORFGBG` | Give the automatic theme a terminal background hint |
| `TEXTUAL_ANIMATIONS` | Use `none` for a still mascot |

See the [CLI reference](cli.md) for launch flags and [Getting started](getting-started.md) for profiles and preferences.
