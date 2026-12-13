# Common workflows

| If you need to… | Start here |
| --- | --- |
| Try Burrow without a broker | [Follow the demo walkthrough](getting-started.md#watch-your-first-messages) |
| Connect to a deployed or local broker | [Connect through Kubernetes](kubernetes.md) or [create a local Docker broker](local-docker.md) |
| Inspect traffic, bindings, or broker health | [Inspect and monitor](inspect.md) or [open the live map](topology.md) |
| Keep messages for later investigation | [Save a capture](sessions.md), then [search it with SQL](query.md) |
| Keep a sample payload for a teammate | [Save a catalog draft](publish.md#build-a-message-catalog) or [share a catalog release](shared-catalogs.md) |
| Recover a failed message | [Sample and replay a dead letter](dead-letters.md) |
| Alert on a delivery or assert it in a test | [Set up a watch or a headless assertion](watches.md) |
| Give an agent access to broker diagnostics | [Register the local MCP server](agents.md) |
| Write messages to files | [Export broker targets](exports.md) or [export masked query results](query.md#export) |

## Find a missing delivery

1. Open **Topology → Tools → Routing and policies**. Enter the affected virtual host, exchange, routing key, and any headers the bindings depend on. Run **Dry run** and check the expected queues and binding results.
2. Open **Topology → Live map** to follow the route, then check **Monitor → Queues** for backlog and **Consumers** for the subscribers.
3. If the publisher can send another test message, open a permitted [exchange tap](inspect.md#watch-and-inspect-messages) before it sends. For retained deliveries, open the stream at an earlier offset or look in a saved capture.
4. For broker-side failures, open **Monitor → Logs**. Use **Previous** if the Kubernetes container recently restarted. [Read broker logs](inspect.md#read-broker-logs)

## Verify a publish from a script

1. Use a writable development profile and an exchange you can safely test against. Open the exchange in **Topology** to check its type and bindings.
2. In a second terminal, start an assertion. This example assumes a topic exchange named `commerce.events` and a profile named `dev`.

    ```bash
    burrow expect --profile dev --exchange commerce.events --binding 'order.*' \
      --confirm-tap --where 'json.status=ready' --timeout 20 --ready --json
    ```

3. Wait for `READY` on stderr. In **Publish → New AMQP**, select that exchange and enter `order.test` and `{"status":"ready"}`. Choose **Review publish**, check the destination, and confirm.
4. Check the JSON output and exit code. If the assertion times out, compare the actual routing key, binding, and condition. [Assertion options and exit codes](watches.md#wait-for-a-match-in-a-script)

## Share part of a capture

1. Open the saved session in **Query**. Set a mask for fields that should be hidden, then run a SELECT for the columns and rows you need.
2. If you are investigating a change, include `message_id` and open two rows to pin a baseline and compare the messages.
3. Open **Export**, choose a destination, then check the exported CSV, JSON Lines, or Parquet file before sharing it. [Masking](query.md#masking) · [Export options](query.md#export)
