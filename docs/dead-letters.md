# Inspect and replay dead letters

Open **Topology → Dead letters** to find candidate dead-letter queues on the active virtual host. Burrow looks at queue arguments, policies, exchanges, and bindings. Discovery can include several candidates when routing depends on the original key or message headers. Use **Show all queues → Mark queue** to add a queue that discovery misses. Marks are saved locally for the current broker and virtual host. You can also start from a queue’s **Tools → Dead letters** menu.

## Read a sample

1. Choose a classic or quorum queue and a sample size from 1 through 100. A sample holds up to 8 MiB.
2. Choose **Sample** and confirm the snapshot. Reading and requeueing can change order, set redelivery flags, and count towards a quorum queue’s delivery limit. Production and unknown environments require production confirmation.
3. Use the arrow keys to inspect a message and ++space++ to select it for replay. The workbench groups sampled messages by the most recent recorded reason, queue, exchange, and routing keys. The preview applies your query masks and message-declared masks. [RabbitMQ dead-letter headers](https://www.rabbitmq.com/docs/dlx#dead-lettered-effects-on-messages)

## Review a replay

**Copy** leaves the originals in the source queue. Use **Original route** when the death header identifies one routing key and the exchange. If metadata is missing, masked, or ambiguous, use **Choose a route**. To send one copy to a test queue named `orders.replay-test`, leave the exchange blank and enter that queue name as the routing key. Check that the queue exists in the active vhost before confirming.

<details class="burrow-walkthrough">
  <summary>Watch a dead-letter copy</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/dead-letter-copy.webp">
      <img src="assets/walkthroughs/dead-letter-copy.gif" alt="The workbench samples a queue, selects one message, reviews a replay route, and displays the result for that message." width="1152" height="773" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">This recording uses a simulated broker and a sample dead letter. <a href="assets/walkthroughs/dead-letter-copy.gif">Open full-size GIF</a></p>
  </div>
</details>

Set the maximum send rate and choose **Review replay**. Burrow shows the exchange, routing key, and predicted destination queues for each selection, then asks for confirmation. The default limit is five messages per second. **Stop** finishes an in-flight confirmation and skips the remaining selections. Each selected message has its own outcome.

**Move** re-reads a bounded window and matches the selected deliveries. It acknowledges an original only after RabbitMQ confirms that the replacement was routed. An interrupted move can leave both a confirmed copy and the original. Other deliveries in the scan may be requeued and reordered, and a selection can fall outside the scan if another consumer changes the queue. [RabbitMQ acknowledgements and publisher confirms](https://www.rabbitmq.com/docs/confirms)

Move requires a durable source with visible policy data and without queue expiration, message TTL, or length limits. A quorum source also needs an explicitly unlimited delivery limit. Burrow skips originals that carry a per-message TTL. Take a fresh sample after a Move. [RabbitMQ quorum delivery limits](https://www.rabbitmq.com/docs/quorum-queues#poison-message-handling)

Replay uses the original body and supported AMQP properties. It drops dead-letter history, delivery counters, expiration, and sender-selected CC and BCC routes so the replay follows the reviewed destination. Use a writable connection for sampling or replay. [Agent replay permissions](agents.md#choose-what-agents-can-do)
