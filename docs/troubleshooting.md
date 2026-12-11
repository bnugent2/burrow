# Troubleshooting

## The TUI looks cramped

Use a UTF-8 terminal with at least 80 columns by 24 rows for the compact layout. Widen the terminal for side-by-side payload and topology details. Press ++ctrl+t++ to switch between Ember and Porcelain. Set `TEXTUAL_ANIMATIONS=none` if redraws are distracting.

## Burrow cannot find my broker

Check the Management URL, credentials, and virtual host in **Settings → Connection**. For a local Docker broker, check **Status** in the local broker dialog. For Kubernetes, confirm the context, namespace, service ports, and port-forward permission. [Kubernetes guide](kubernetes.md)

## The installer or update check fails

Confirm that the GitLab Pages and Artifactory URLs resolve from your network. Check the configured PyPI index and your corporate certificate trust. [Install and update](install.md)

## The integration suite skips

Run `just services-up` from a terminal that can access Docker and rerun `just test-integration`. The test runner uses a separate broker from the offline demo. [Development](development.md)

## Why is there no sound over SSH?

Audio would play on the machine running Burrow. Over SSH Burrow uses in-app toasts, an eligible terminal popup, or a terminal bell. See [Notifications](notifications.md) for protocol selection and tmux passthrough.
