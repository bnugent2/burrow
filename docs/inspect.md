# Inspect and monitor RabbitMQ

Use **Topology** to browse exchanges, queues, streams, and bindings. Choose **Tools → Routing and policies** to trace expected destinations, inspect policies, or compare a saved virtual-host topology snapshot.

## Watch and inspect messages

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

- **Tap exchange** uses a temporary queue for future traffic.
- **Watch explicit bindings** mirrors named queue bindings. The watch cannot see direct publishes through the default exchange.
- **Snapshot and requeue** samples up to 100 ready messages from a classic or quorum queue. Requeueing may affect order or delivery counts.
- **Read stream** consumes from a native RabbitMQ stream offset.
- **Message tools** shows decoded or raw hex payloads, copies a preview, bookmarks messages, and opens a captured copy in the publisher. Protobuf uses the optional `proto` extra and a local descriptor mapping.

Use a **read-only** connection profile to keep monitoring and topology access while preventing broker mutations, queue consumption, and temporary taps.

## Monitor health

<details class="burrow-walkthrough">
  <summary>Watch the monitoring overview</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/queue-monitor.webp">
      <img src="assets/walkthroughs/queue-monitor.gif" alt="The monitor shows broker graphs, queue health, then a table of active consumers." width="1152" height="820" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">Demo mode · Monitor → Overview → Queues → Consumers · <a href="assets/walkthroughs/queue-monitor.gif">Open full-size GIF</a></p>
  </div>
</details>

**Monitor → Health** charts ready and unacknowledged messages, publishes, and deliveries using RabbitMQ Management. The health summary adds running nodes, memory and disk alarms, resource usage, and RabbitMQ pod readiness and restarts when available. The other tabs show individual queues, consumers, nodes, and connections. Select a queue to see depth, message rates, policy, and recent trends. When the ready depth is consistently falling, Burrow estimates the time until it empties.

**Purge queue** removes ready messages from a classic or quorum queue after confirmation. Native streams use retention policies. In Kubernetes mode, the **Kubernetes** monitor also shows pod status and resource data when available.


### Read broker logs

Open **Monitor → Logs** while connected through Kubernetes or to a Burrow-managed local Docker broker. Choose a RabbitMQ pod or container, then select **Last 200** for a snapshot or **Follow** for new entries. For a restarted Kubernetes container, use **Previous** where the pod log is still available. The filter applies to the 1,000 most recent lines kept in memory. Leaving the tab or switching brokers stops the viewer. A direct RabbitMQ connection by itself has no log source in Burrow.

### Chart Prometheus history

In **Settings → Connection**, enter the **Prometheus URL** and the exact **Prometheus job** for the RabbitMQ deployment. Use a scrape job dedicated to this deployment so the series do not combine unrelated brokers. Save and reconnect using the profile. Choose **Monitor → History** for a 15-minute, 1-hour, 6-hour, or 24-hour chart. History includes backlog, message rates, resident memory, free disk, and healthy scrape targets when those metrics are present. Use an endpoint reachable from your terminal. Burrow makes read-only queries and does not send RabbitMQ credentials to Prometheus.

A missing result means Prometheus did not return samples for the selected metric and range. Live Health charts remain available through RabbitMQ Management. [Prometheus range query API](https://prometheus.io/docs/prometheus/latest/querying/api/#range-queries) · [RabbitMQ metrics](https://github.com/rabbitmq/rabbitmq-server/blob/main/deps/rabbitmq_prometheus/metrics.md)
