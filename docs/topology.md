# Live topology

Open **Topology → Live map**, choose **Open live topology map** from the command palette, or start here directly.

```sh
burrow topology
burrow topology --profile NAME --kubernetes
burrow topology --demo --scenario cycle
```

The map shows exchanges, queues and streams, routing keys, and consumers from left to right. Select a node to inspect its rates, queue depth, consumers, and links. Choose **Source browser** to return to queue creation, message capture, and routing tools. [Inspect and monitor RabbitMQ](inspect.md)

![Burrow’s topology map with a simulated exchange cycle, queues, and consumers](assets/walkthroughs/live-topology.svg)

Try `fanout`, `topic`, `chain`, `cycle`, or `large` with `--scenario`. Each demo generates traffic. To watch the recording without running Burrow, download it and run `asciinema play live-topology.cast`. [Download the terminal recording](assets/walkthroughs/live-topology.cast)

## Controls

| Key or gesture | Action |
| --- | --- |
| Hover, click, or ++enter++ | Preview a node, then open its inspector |
| Drag or ++arrow-left++ / ++arrow-right++ / ++arrow-up++ / ++arrow-down++ | Pan. With a selection, the arrows move to a nearby node. |
| Wheel, ++plus++, ++minus++, ++f++ | Zoom around the pointer or selection, or fit the graph |
| ++slash++ and ++enter++ | Fuzzy find a node, jump to it, and open its inspector |
| ++t++ and ++escape++ | Cycle traces through both directions, upstream, and downstream. Clear the selection with ++escape++. |
| ++v++, ++a++, ++c++ | Focus the vhost picker, filter active nodes, or expand and collapse a cluster |
| ++space++, ++bracket-left++, ++bracket-right++ | Pause motion, slow it down, or speed it up. Broker polling continues. |
| ++g++, ++m++, ++l++ | Switch graph/list, toggle the minimap, or toggle the legend |
| ++r++, ++question++, ++f12++ | Refresh, see help, or toggle frame diagnostics |

The picker starts on the profile’s active vhost. Choose **All accessible vhosts** to see everything the Management API account can access. Individual vhosts are listed when RabbitMQ permits listing them. Burrow starts with groups collapsed when a vhost has more than 60 nodes of the same type. Search can expand the selected node’s group automatically.

## Reading traffic and health

- Diamonds are exchanges, squares are queues or streams, and circles are consumers. Exchange types have distinct borders. The ASCII surface uses `E`, `Q`, and `C`.
- Queue bars track ready and unacknowledged messages. A **!** marks a queue at or above the configured critical ready or unacked threshold. Higher zoom shows recent depth history. Select a queue for exact counts.
- Exchange publish rates come from the Management API. The headline sums those rates across visible vhosts. Exchange-to-exchange traffic can contribute to more than one exchange’s total.
- Edge rates are estimates. Burrow divides the destination publish rate among incoming bindings and divides each queue’s delivery rate among its consumer links. Links to inactive consumers stay still. Burrow displays exchanges without inferring which producers published.
- **Snapshot** uses definitions from the connected broker. It shows exchanges, queues, and bindings without live rates or consumers. Choose **Go live** to resume polling. The map uses HTTP GET throughout, including on writable profiles.
- When polling fails, the map keeps the last successful data, shows its age, and retries with capped backoff. Authentication and permission errors show an explanation without exposing credentials.

## Terminal support

Set **Settings → Preferences → Reduce motion**, pass `--no-animation`, or set `BURROW_REDUCE_MOTION=1` to replace moving particles with static direction markers. `--ascii` uses plain graph glyphs and `NO_COLOR` disables colors through Textual. Below 100 × 30, Burrow automatically uses the read-only tree. SSH uses a lower frame target and fewer particles.

Preferences also control rate polling (2 seconds), structure polling (10 seconds), ready threshold (1,000), and unacked threshold (500). Timing and benchmark methodology are recorded in the [performance ADR](adr/0006-topology-performance.md).
