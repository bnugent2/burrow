# Troubleshooting

## The TUI looks cramped

Use a UTF-8 terminal with at least 80 columns by 24 rows for the compact layout. Widen the terminal for side-by-side payload and topology details. Press ++ctrl+t++ to switch between Ember and Porcelain. Set `TEXTUAL_ANIMATIONS=none` if redraws are distracting.

## Burrow cannot find my broker

Check the Management URL, credentials, and virtual host in **Settings → Connection**. For a local Docker broker, check **Status** in the local broker dialog. For Kubernetes, confirm the context, namespace, service ports, and port-forward permission. [Kubernetes guide](kubernetes.md)

If topology loads but a capture cannot start, check the AMQP URL and the account's permissions for the source. Management and AMQP use separate endpoints. A read-only profile also disables actions that need a temporary queue or an ordinary queue consumer. [Choose a message source](inspect.md#watch-and-inspect-messages)

## A capture or query shows no messages

- For an exchange tap, start the tap before publishing and check that its binding matches the routing key. A tap waits for future traffic.
- For a native stream, start at `first` to read retained deliveries. The `next` offset waits for new ones.
- In **Stream**, choose **Resume** if paused. Clear the search and routing filters to see the buffered traffic. A previous **Capture matching only** setting may have discarded skipped deliveries.
- In **Query**, choose **Reload** if a saved capture is missing. Run a simple SELECT without filters to check the source. If rows appear, check the original WHERE clause and whether masking hides a field the condition depends on. [Query messages](query.md)
- In a script, wait for `READY` before sending the test publish. [Headless assertions](watches.md#wait-for-a-match-in-a-script)

## The file picker does not respond to a drop

Open **Browse…** first and try pasting the path into its location field. In an SSH session the picker reads the remote filesystem, so transfer a local file to that machine before selecting it. If **System dialog…** is unavailable, use the in-terminal browser. [Choose files and folders](file-picker.md)

## A shared catalog will not sync

Try **Review sync** to see the source error. Verify the release branch or catalog URL, the configured credential source, and network access from the machine running Burrow. Check that the index points to an uploaded version file with the expected hash. If a release fails review, the previous active version remains usable from the cache. [Shared catalog setup and releases](shared-catalogs.md)

## The installer or update check fails

Confirm that the GitLab Pages and Artifactory URLs resolve from your network. Check the configured PyPI index and your corporate certificate trust. [Install and update](install.md)

## The integration suite skips

Run `just services-up` from a terminal that can access Docker and rerun `just test-integration`. The test runner uses a separate broker from the offline demo. [Development](development.md)

## Why is there no sound over SSH?

Audio would play on the machine running Burrow. Over SSH Burrow uses in-app toasts, an eligible terminal popup, or a terminal bell. See [Notifications](notifications.md) for protocol selection and tmux passthrough.
