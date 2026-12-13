# Watch and assert RabbitMQ messages

## Watch a source in the TUI

Open a capture in **Stream**, then choose **Watch rules**. For a native stream, you can also choose **Watches** in **Query** and start **Follow**. To alert on a failed order from the checkout service, name the rule and enter `routing_key=order.* property.app_id=checkout json.status=failed`. Save it and leave the capture running. Select an existing rule to edit or remove it.

Rules apply to new deliveries the TUI is already reading from that source. Pausing the Stream display leaves the capture and its watches running. A watch requires an open TUI and an active read. For a queue capture, the existing queue confirmation still applies because reading can consume and acknowledge messages, including those that never match a rule.

Burrow sends a generic attention notification through the configured [notification channels](notifications.md). It includes no message data. The default cooldown is one alert every 30 seconds across the workspace. Change **Watch notification cooldown** under **Settings → Preferences**.

## Write a condition

Separate field-value terms with spaces. Every term must match. Wrap values with spaces in quotes, for example `json.status="Ready now"`.

| Field | Example | Match |
| --- | --- | --- |
| Routing key | `routing_key=order.*` | A RabbitMQ topic pattern. `*` matches one word and `#` matches zero or more. |
| Header | `header.team=ops` | An AMQP header value |
| Property | `property.app_id=checkout` | An AMQP message property |
| JSON field | `json.items.0.status=ready` | A dot-delimited path, with zero-based array indexes |

Routing keys and field names are case-sensitive. Other values compare case-insensitively. Burrow applies configured and message-declared masks before evaluating conditions, so a value hidden by masking is unavailable for matching.

## Wait for a match in a script

Use a saved profile and choose a native stream or an exchange. An assertion passes after one match by default and listens for up to 30 seconds. It examines at most 100 deliveries. Use `--count` and `--timeout` to change the target and listening duration.

```sh
burrow expect --profile dev --stream orders.audit --where 'routing_key=order.* json.status=ready' --ready --json
burrow expect --profile dev --exchange commerce.events --binding 'order.*' --confirm-tap --where 'property.app_id=checkout' --count 2 --timeout 20 --ready
```

Start the assertion before publishing the test message. With `--ready`, wait for `READY` on stderr, which means the broker has registered the consumer. JSON results go to stdout and include the outcome, reason, matched count, and received count. [Try the full publish-and-assert workflow](workflows.md#verify-a-publish-from-a-script)

| Exit code | Meaning |
| --- | --- |
| 0 | The expected number of messages matched |
| 1 | The listening deadline expired before enough messages matched |
| 2 | Invalid input, connection or startup failure, or the scan limit was reached |
| 130 | The assertion was interrupted |

Native stream assertions start at `next` by default. Use `--offset first` or `--offset last` to read retained messages. Stream reads use an independent consumer and leave retained deliveries available to other consumers.

For an exchange, Burrow creates an exclusive auto-delete queue and a binding. Use `--confirm-tap` on a writable, non-production profile. Supply a binding key for a direct exchange. Burrow closes the consumer and its temporary queue when the assertion ends.

## Use MCP assertions

Call `expect_messages` with the source kind, name and condition. For an exchange tap, enable **Allow agent assertion taps** on the non-production profile and set `confirm_tap` for the call. MCP works with native streams under the existing read permissions. Clients that request progress receive a **Ready** message when the consumer is registered. Start the assertion and wait for that signal before triggering a fast publish. See [Connect an agent](agents.md).
