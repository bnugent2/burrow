# Notifications

Open **Settings → Preferences → Notifications** to choose channels, volume, and privacy options. Use ++ctrl+p++ to toggle sounds or desktop notifications, or to send a test alert.

| Event | Burrow examples | Delivery |
| --- | --- | --- |
| Done | Batch export completed, RabbitMQ confirmed a publish, or a queue purge finished | Information toast. External channels qualify after 10 seconds by default or when Burrow is unfocused. |
| Failed | Export could not finish, stream interrupted, or RabbitMQ rejected a publish | Error toast and eligible external channels. |
| Attention | A confirmation, including publishing or a purge, awaits a response | Warning toast. External alerts are skipped when Burrow is focused and the prompt is visible. |
| Info | Status, manual cancellation, or an update check result | Information toast. Set `info_external` to opt into other channels. |

Toasts and quiet local sounds are on by default. The terminal bell and native desktop notifications are off. Failure and attention alerts can use the bell when the enabled sound channel fails and no popup was sent. Closely spaced alerts with the same event and title are grouped into one counted toast. Burrow uses Textual's app-focus state for popup filtering and the task duration for completion sounds.

Sounds and the bell accompany an in-app toast or external popup. Keep at least one visual channel enabled to hear an alert.

## Configure

Burrow stores these preferences in the `notifications` object of its existing [JSON settings file](configuration.md). Old settings files use the defaults automatically.

| Key | Default | Effect |
| --- | --- | --- |
| `enabled` | `true` | Allow external channels. |
| `toast` | `true` | Show an in-app toast. |
| `bell` | `false` | Allow a terminal bell as a fallback. |
| `sound` | `true` | Play short sounds in a local TTY. |
| `sound_volume` | `0.6` | Scale volume between 0 and 1 on players that support it. Zero mutes sound. |
| `sound_dir` | `""` | Optional directory of WAV overrides. |
| `desktop` | `false` | Allow native OS notifications when the desktop extra is installed. |
| `osc` | `"auto"` | Choose terminal popups automatically, force `"9"`, `"777"`, or `"99"`, or use `"off"`. |
| `min_duration_seconds` | `10` | Minimum task duration for a completion alert while focused. |
| `only_when_unfocused` | `true` | Hold native and terminal popups while Textual reports Burrow is focused. |
| `show_details` | `false` | Include the notification title and message in native and terminal popups. |
| `debounce_ms` | `750` | Minimum interval between external alerts. |
| `info_external` | `false` | Allow informational alerts outside the TUI. |

Use `BURROW_NO_SOUND=1` to skip sound or `BURROW_NOTIFY=0` to skip external channels. CLI flags take precedence over the environment and saved preferences. `--quiet` keeps configured toasts and mutes external channels. Use `--no-sound` or `--no-desktop-notify` to mute a specific channel.

## Platforms and remote sessions

| Session | Sound player | Desktop and terminal alerts |
| --- | --- | --- |
| Native Windows | Windows sound API. Volume follows the file and system settings. | Desktop extra or a configured terminal protocol. |
| macOS | `afplay` | Desktop extra or a supported terminal. |
| Local Linux | Tries `pw-play`, `paplay`, then `aplay` until playback succeeds. `aplay` uses system volume. | Desktop extra with a notification service, or a supported terminal. |
| SSH, containers, WSL | Toast, terminal popup, and bell are available depending on the terminal. | The terminal on your device handles OSC and the bell. |
| Headless, CI, or `TERM=dumb` | In-app or CLI test output. | External channels are muted. |

To enable native desktop alerts, install the same package with the optional extra, for example `uv tool install 'burrow[desktop]' --default-index "$BURROW_DOCS_INDEX_URL"`, then enable **Desktop notifications**. On macOS or Windows, allow notifications for the terminal or app in the operating system if prompted. Burrow prefers the native popup when enabled and uses a terminal popup as a fallback.

On macOS, native notifications require a signed Python framework or app bundle. A regular terminal install can use OSC when the native backend is unavailable. [Desktop Notifier's macOS notes](https://pypi.org/project/desktop-notifier/#notes-on-macos)

| Terminal detected by Auto | Protocol used | Reference |
| --- | --- | --- |
| kitty | OSC 99 | [kitty notification protocol](https://sw.kovidgoyal.net/kitty/desktop-notifications/) |
| WezTerm | OSC 777 | [WezTerm notification handling](https://wezterm.org/config/lua/config/notification_handling.html) |
| Ghostty | OSC 777 | [Ghostty desktop notification option](https://ghostty.org/docs/config/reference) |
| iTerm2 | OSC 9 | [iTerm2 control sequences](https://iterm2.com/documentation-escape-codes.html) |
| Other or unidentified | Explicit setting required | Check your terminal's documentation before choosing a protocol. |

SSH may drop terminal identification variables. Set the OSC protocol explicitly when Auto cannot identify your terminal. With tmux 3.3 or later, use `set -g allow-passthrough on` in `~/.tmux.conf` for wrapped terminal notifications. [tmux passthrough documentation](https://github.com/tmux/tmux/wiki/FAQ#what-is-the-passthrough-escape-sequence-and-how-do-i-use-it)

Native and terminal popups can appear on lock screens and in terminal tabs. Burrow sends generic text such as “Task finished” by default. Leave **Include details in external popups** off where broker names, paths, or failure details should stay inside Burrow.

## Test and customize

Run `burrow notify-test --event done` in each terminal you use, including inside tmux. The command also accepts `error`, `attention`, and `info`. It exercises enabled channels without connecting to a broker and reports whether sound played, was skipped, or was unavailable. Info uses external channels only when enabled.

Run `just sounds-preview` from the repository to audition all four sounds on speakers or headphones. Burrow synthesizes the original sounds from sine tones, with configurable envelopes and a quiet bell-like partial. The assets are covered by the Transmax license shipped with the repository and package; they contain no third-party samples. Adjust `scripts/sounds.toml`, run `just sounds`, then run `just sounds-check`. To override individual notes without building Burrow, put `done.wav`, `error.wav`, `attention.wav`, or `info.wav` in your configured sound directory.
