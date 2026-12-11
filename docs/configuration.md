# Configuration

Use the **Settings** tab to save connection profiles or set preferences. Press ++f1++ on a field for its default and allowed values. Run `burrow configure` to reopen first-run setup.

## Files and overrides

Burrow uses platform-specific configuration directories:

| Platform | Settings |
| --- | --- |
| Linux | `$XDG_CONFIG_HOME/burrow/settings.json` or `~/.config/burrow/settings.json` |
| macOS | `~/Library/Application Support/burrow/settings.json` |
| Windows | `%APPDATA%\burrow\settings.json` |

An existing macOS file in `~/.config/burrow/settings.json` still works. Use `--config PATH` to load an alternate file and `--database PATH` to enable SQLite capture for a run. SQLite capture search requires FTS5.

## Connection environment

| Variable | Purpose |
| --- | --- |
| `RABBITMQ_AMQP_URL` | AMQP URL and virtual host for the default connection |
| `RABBITMQ_MANAGEMENT_URL` | Management URL |
| `RABBITMQ_USER` | Management username and username for the default AMQP URL |
| `RABBITMQ_PASSWORD` | Management password and password for the default AMQP URL |
| `BURROW_UPDATE_INDEX` | Package index for update checks |
| `TEXTUAL_ANIMATIONS` | Use `none` for a still mascot |

See the [CLI reference](cli.md) for launch flags and [Getting started](getting-started.md) for profiles and preferences.
