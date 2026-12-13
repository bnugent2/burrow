# ADR 0006 · Topology rendering performance

## Method

Run `just topology-bench` and `just profile-topology`. The benchmark uses a fixed 120 × 40 cell viewport and the same rasterizer, styles, and Strip builder as the TUI. It pans the expanded graphs and times updates before terminal transport or Textual compositor scheduling. A separate GitLab job records the results as JSON and checks them against performance thresholds.

The spike rendered orthogonal wires and particles into Strips for 300 routes with a p95 of 4.62 ms. In the integrated renderer, cProfile identified per-cell Segment creation and Rich style merging as the main dynamic cost. Grouping same-style cells during Strip construction reduced expanded 300-queue p95 from 7.49 ms to 1.39 ms for dynamic frames, and static rebuilds from 18.80 ms to 13.63 ms on the development host.

| Scenario | Queues | View | Layout | Static rebuild p95 | Dynamic frame p95 |
| --- | ---: | --- | ---: | ---: | ---: |
| Fanout | 5 | Standard | 0.37 ms | 2.21 ms | 0.35 ms |
| Topic | 5 | Standard | 0.28 ms | 2.86 ms | 0.41 ms |
| Chain | 5 | Standard | 0.24 ms | 3.02 ms | 0.69 ms |
| Cycle | 5 | Standard | 0.31 ms | 3.54 ms | 0.68 ms |
| Large | 300 | Clustered | 1.60 ms | 0.56 ms | 0.16 ms |
| Large | 300 | Expanded | 7.96 ms | 14.50 ms | 1.59 ms |
| Large | 1,000 | Clustered | 6.44 ms | 0.68 ms | 0.22 ms |
| Large | 1,000 | Expanded | 49.19 ms | 54.49 ms | 4.29 ms |

The measurements include Strip preparation. Terminal emulation, SSH latency, and the GitLab runner can change observed frame times. If frames remain over budget, the governor drops to 15 fps, lowers the particle cap, and then removes halos. It raises the limits again when frame times stay below budget. The map stops scheduling animation frames while idle and keeps polling the broker.
