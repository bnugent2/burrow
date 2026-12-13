# Inspect and monitor RabbitMQ

Use **Topology** to browse exchanges, queues, streams, and bindings. Choose **Tools → Routing and policies** to open the route dry run, inspect policies, or compare a saved virtual-host topology snapshot.

## Preview a route

Enter the virtual host, exchange, routing key and optional JSON object of message headers, then choose **Dry run**. Leave the exchange blank for the default exchange. Burrow reads the selected virtual host and shows expected queues, each examined binding's result, and routing notes. The preview performs no publish.

Direct, fanout, topic and headers routing are supported, including exchange-to-exchange bindings, cycles, and alternate exchanges. Unpredictable exchange types and missing policy data are flagged in the output. The preview uses the entered key and JSON headers. [RabbitMQ exchanges](https://www.rabbitmq.com/docs/exchanges) · [Alternate exchanges](https://www.rabbitmq.com/docs/ae)

### Compare routing before and after a change

1. Open **Routing and policies** on the virtual host you want to track. Run **Dry run** to load the current routing data.
2. Choose **Save snapshot** and select a new JSON filename. The snapshot contains topology and policies. Keep it with the records for the change.
3. After the change, run **Dry run** again on the same virtual host, then choose **Compare file** and select the earlier snapshot. Read the added, removed, and changed entries, and check for sections unavailable to your credentials.

### Declare a test queue

On a writable test connection, choose **Topology → New queue** or **Declare a queue** in the command palette. Enter the name, choose whether the queue is **Durable**, then confirm. The form declares a queue on the current virtual host.

## Filter by routing key

In **Stream**, choose **Routing keys** after opening a source. Select observed or bound keys, or enter topic patterns one per line. Use `*` for one word and `#` for zero or more words. A message matches if any selected key or pattern matches.

By default, the filter hides non-matches in the inspector and keeps them in the buffer and saved capture. The summary shows routing matches against the buffered total. You can change or clear the filter while paused. Choose **Capture matching only** to skip non-matches from that point forward. Clearing this mode reveals previously buffered messages. Skipped deliveries remain absent from the buffer and saved capture. Queue reads still have the usual delivery and acknowledgement effects for non-matches.

Burrow remembers choices by connection and source. Turn off **Remember routing filters** in **Settings → Preferences** to start reopened sources with an empty selection.

## Compare messages

In **Stream** or **Sessions**, select a message and choose **Message tools → Pin baseline**. Open the tools on another message and choose **Compare**. The baseline stays available as you switch views. In **Query**, open a result row that includes a capture's `message_id` to find the same controls.

The diff shows changed metadata, AMQP properties and headers, and JSON fields. It falls back to text or byte differences for other payload formats. The comparison always applies configured and message-declared masks from both messages. Timestamps and message IDs are ignored by default. Edit **Ignored fields** to add or remove JSON Pointers such as `/payload/updatedAt` or `/headers/traceparent`.

## Watch and inspect messages

Use [Watch rules](watches.md#watch-a-source-in-the-tui) to get a notification when a delivery matches a condition during capture.

<details class="burrow-walkthrough">
  <summary>Watch a live message inspection</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/topology-and-live.webp">
      <img src="assets/walkthroughs/topology-and-live.gif" alt="The Topology view shows an exchange’s bindings. The live stream shows a list of deliveries alongside the selected JSON payload." width="1152" height="820" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">Demo mode · View bindings → Tap exchange → Pause → Filter · <a href="assets/walkthroughs/topology-and-live.gif">Open full-size GIF</a></p>
  </div>
</details>

In the **Topology** source browser, filter the list by name and highlight a row to see its bindings. Choose a read method for the source and its delivery guarantees.

| Action | What it reads |
| --- | --- |
| **Tap exchange** | Future matching publishes through a temporary queue on a direct, topic, or fanout exchange. Choose a binding key for direct or topic routing. |
| **Tools → Watch bindings** | Future traffic through a queue's named exchange bindings. It cannot see direct publishes through the default exchange. |
| **Tools → Snapshot and requeue** | Up to 100 ready messages from a classic or quorum queue. Requeueing can change order or delivery counts. |
| **Consume queue** | Deliveries as an ordinary consumer. Acknowledgements remove the messages from the queue. |
| **Read stream** | Messages from a native stream starting at `first`, `last`, `next`, a numeric offset, a relative time such as `5m`, or an ISO timestamp with a timezone. |
| **Tap dataset** | Future traffic for a dataset in [Delivery Stream mode](publish.md#inspect-delivery-stream-captures). |

A **read-only** profile keeps monitoring and topology available and disables broker mutations, queue consumption, and temporary taps.

### Inspect the capture

In **Stream**, choose **Pause** to freeze the list while capture and watches continue. **Resume** returns to the live list. Use **Follow** to keep the latest message selected, and **Stop** to end the read. Search for text or use filters such as `header.event=created json.order.region="North QLD"`.

Select a delivery and open **Message tools**. **Decoded** shows the body after supported decompression, and **Raw hex** shows the bytes. **Copy payload** copies the current preview. Use **Add bookmark** and **Next visible bookmark** to move between bookmarks in the current inspector. **Publish a copy** opens the composer for review.

### Decode a Protobuf payload

1. Install Burrow with the [optional `proto` extra](install.md#install-with-uv-directly). Use the schema that produced the message to generate a descriptor set with `protoc`. The descriptor set can be up to 4 MiB.

    ```sh
    protoc --include_imports --descriptor_set_out=events.desc events.proto
    ```

2. Save a decoder file such as `decoder.json` next to the descriptor. Map routing keys to fully qualified message names from the schema.

    ```json
    {
      "descriptor": "events.desc",
      "routes": {
        "order.paid": "orders.Payment",
        "order.*": "orders.OrderEvent"
      }
    }
    ```

3. In **Settings → Connection**, choose the JSON file under **Protobuf decoder config**, save the profile, and reconnect. Open a message and choose **Message tools → Protobuf**.

The decoder checks exact routing keys first, then uses the first matching shell-style pattern in the file. A `*` can cross dots in a key. Use the fully qualified type that matches the wire format for each route.

## Monitor health

<details class="burrow-walkthrough">
  <summary>Watch the monitoring overview</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/queue-monitor.webp">
      <img src="assets/walkthroughs/queue-monitor.gif" alt="The monitor shows broker graphs, queue health, then a table of active consumers." width="1152" height="820" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">The broker overview in this recording is now called Health. <a href="assets/walkthroughs/queue-monitor.gif">Open full-size GIF</a></p>
  </div>
</details>

**Monitor → Health** charts ready and unacknowledged messages, publishes, and deliveries using RabbitMQ Management. The health summary adds running nodes, memory and disk alarms, resource usage, and RabbitMQ pod readiness and restarts when available. The other tabs show individual queues, consumers, nodes, and connections. Select a queue to see depth, message rates, policy, and recent trends. When the ready depth is consistently falling, Burrow estimates the time until it empties.

**Purge queue** removes ready messages from a classic or quorum queue after confirmation. Native streams use retention policies. In Kubernetes mode, the **Kubernetes** monitor also shows pod status and resource data when available.

### Read broker logs

Open **Monitor → Logs** while connected through Kubernetes or to a Burrow-managed local Docker broker. Choose a RabbitMQ pod or container, then select **Last 200** for a snapshot or **Follow** for new entries. For a restarted Kubernetes container, use **Previous** where the pod log is still available. The filter applies to the 1,000 most recent lines kept in memory. Leaving the tab or switching brokers stops the viewer. A direct RabbitMQ connection by itself has no log source in Burrow.

### Chart Prometheus history

In **Settings → Connection**, enter the **Prometheus URL** and the exact **Prometheus job** for the RabbitMQ deployment. Use a scrape job dedicated to this deployment so the series do not combine unrelated brokers. Save and reconnect using the profile. Choose **Monitor → History** for a 15-minute, 1-hour, 6-hour, or 24-hour chart. History includes backlog, message rates, resident memory, free disk, and healthy scrape targets when those metrics are present. Use an endpoint reachable from your terminal. Burrow makes read-only queries and does not send RabbitMQ credentials to Prometheus.

A missing result means Prometheus did not return samples for the selected metric and range. Live Health charts remain available through RabbitMQ Management. [Prometheus range query API](https://prometheus.io/docs/prometheus/latest/querying/api/#range-queries) · [RabbitMQ metrics](https://github.com/rabbitmq/rabbitmq-server/blob/main/deps/rabbitmq_prometheus/metrics.md)
