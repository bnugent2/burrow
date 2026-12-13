from __future__ import annotations

import asyncio
from collections import deque
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import TYPE_CHECKING, cast

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Input, Label, Sparkline, TabbedContent, TabPane
from textual.worker import Worker

from burrow.broker.client import Broker, BrokerError, DemoBroker, segment
from burrow.broker.health_history import HealthHistory
from burrow.broker.kube import Tunnel, rabbitmq_pods, service_endpoints
from burrow.core.models import Delivery, terminal_text
from burrow.notifications import NotificationEvent
from burrow.publish.delivery_stream import topology_dataset
from burrow.screens.logs_view import BrokerLogs
from burrow.ui.lazy import LazyView, after_build
from burrow.ui.widgets import ActivityLabel, Question

if TYPE_CHECKING:
    from burrow.app import BurrowApp

POLL_SECONDS = 5
QUEUE_HISTORY_LIMIT = 200
QUEUE_COLUMNS = (
    "name,type,state,messages,messages_ready,messages_unacknowledged,consumers,message_stats,"
    "node,memory,policy,arguments,effective_policy_definition"
)
METRICS = (
    ("ready", "Ready", ""),
    ("unacked", "Unacknowledged", ""),
    ("publish", "Published", "/s"),
    ("deliver", "Delivered", "/s"),
)
NODE_METRICS = (
    ("memory", "Memory used", " MiB"),
    ("disk", "Lowest free disk", " GiB"),
    ("online", "Running nodes", ""),
    ("alarms", "Resource alarms", ""),
)
COLUMNS = {
    "queues": (
        "Queue / stream",
        "Type",
        "State",
        "Ready",
        "Unacked",
        "Consumers",
        "In/s",
        "Out/s",
        "Health",
    ),
    "consumers": (
        "Queue / stream",
        "Consumer",
        "Protocol",
        "State",
        "Ack",
        "Prefetch / credit",
        "Connection",
    ),
    "nodes": ("Node", "State", "Memory / limit", "Disk free", "FDs", "Uptime"),
    "connections": ("Connection", "User", "Protocol", "State", "Channels", "Node"),
    "kubernetes": ("Pod", "Status", "Ready", "Restarts", "CPU", "Memory", "Node"),
    "delivery": ("Dataset", "Batches/s", "Records/s", "Flagged batches", "Queue ready", "Streams"),
}


def number(value: int | float | None, *, rate: bool = False) -> str:
    return "—" if value is None else f"{value:,.1f}" if rate else f"{value:,.0f}"


def queue_health(queue: dict, samples: list[tuple[float, int]]) -> tuple[int, str]:
    state = queue.get("state")
    if state and state not in {"running", "idle", "live"}:
        return 3, f"State: {state}"
    if queue.get("type") == "stream":
        return 0, "Retention"
    if queue.get("messages_ready") and queue.get("consumers") == 0:
        return 2, "No consumers"
    if len(samples) >= 3 and all(
        a[1] < b[1] for a, b in zip(samples[-3:-1], samples[-2:], strict=True)
    ):
        return 1, "Growing"
    if queue.get("messages_unacknowledged"):
        return 0, "In flight"
    return 0, "—"


def drain_time(samples: list[tuple[float, int]]) -> str:
    recent = samples[-8:]
    if len(recent) < 4 or recent[-1][1] <= 0:
        return ""
    rates = [
        (old - new) / (end - start)
        for (start, old), (end, new) in zip(recent[:-1], recent[1:], strict=True)
        if end > start and end - start <= 2 * POLL_SECONDS
    ]
    if len(rates) != len(recent) - 1 or min(rates) <= 0 or max(rates) > 3 * min(rates):
        return ""
    seconds = recent[-1][1] * (recent[-1][0] - recent[0][0]) / (recent[0][1] - recent[-1][1])
    return (
        f"Estimated empty in ~{max(1, round(seconds))} s"
        if seconds < 90
        else f"Estimated empty in ~{round(seconds / 60):,} min"
    )


def bytes_value(value: int | None) -> str:
    if value is None:
        return "—"
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return "—"


def rate(data: dict, key: str) -> float | None:
    return (data.get("message_stats", {}).get(f"{key}_details") or {}).get("rate")


def alarm_state(node: dict) -> str:
    alarms = [
        title
        for key, title in (("mem_alarm", "Memory"), ("disk_free_alarm", "Disk"))
        if node.get(key)
    ]
    if alarms:
        return " + ".join(alarms) + " alarm"
    running = node.get("running")
    return "Running" if running else "Down" if running is False else "—"


def observed_datasets(deliveries: list[Delivery]) -> dict[tuple[str, str], tuple[int, int, int]]:
    counts: dict[tuple[str, str], tuple[int, int, int]] = {}
    for delivery in deliveries:
        envelope, summary = delivery.envelope, delivery.batch_counts
        if envelope is not None and summary is not None:
            batches, records, flagged = counts.get(envelope.dataset_key, (0, 0, 0))
            counts[envelope.dataset_key] = batches + 1, records + summary[0], flagged + summary[1]
    return counts


class MetricCard(Vertical):
    def __init__(self, key: str, title: str, unit: str) -> None:
        super().__init__(id=f"metric-{key}", classes="metric-card")
        self.heading = title
        self.unit = unit
        self.samples: deque[float] = deque(maxlen=60)

    def compose(self) -> ComposeResult:
        yield Label(self.heading, classes="metric-label")
        yield Label("—", classes="metric-value")
        yield Sparkline(summary_function=max)

    def display_sample(self, value: float | None) -> None:
        if value is not None:
            self.samples.append(value)
        self.query_one(".metric-value", Label).update(
            number(value, rate=bool(self.unit)) + (self.unit if value is not None else "")
        )
        self.query_one(Sparkline).data = list(self.samples) if len(self.samples) > 1 else []


class MonitoringView(LazyView):
    def __init__(self) -> None:
        super().__init__(id="monitor")
        self.polling = True
        self.pending: Worker | None = None
        self.pending_pane = ""
        self.queue_rows: dict[str, dict] = {}
        self.queue_samples: dict[str, deque[tuple[float, int]]] = {}
        self.purging = False
        self.latest: dict[str, str] = {}
        self.state_hint: dict[str, str] = {}
        self.logs = BrokerLogs()
        self.history = HealthHistory()

    @property
    def burrow(self) -> BurrowApp:
        return cast("BurrowApp", self.app)

    def compose_body(self) -> ComposeResult:
        with Horizontal(id="monitor-header"):
            yield Label("Monitoring", classes="view-title")
            yield Button("Pause", id="monitor-pause")
            yield Button("Refresh", id="monitor-refresh")
        with TabbedContent(id="monitor-tabs"):
            with TabPane("Health", id="mon-overview"), VerticalScroll(id="monitor-overview"):
                with Horizontal(id="monitor-metrics"):
                    for metric in METRICS:
                        yield MetricCard(*metric)
                yield Label("Waiting for the broker…", id="monitor-overview-info", markup=False)
                with Horizontal(id="monitor-node-metrics"):
                    for metric in NODE_METRICS:
                        yield MetricCard(*metric)
                yield Label("", id="monitor-health-info", markup=False)
            for pane, title in (
                ("queues", "Queues"),
                ("consumers", "Consumers"),
                ("nodes", "Nodes"),
                ("connections", "Connections"),
                ("kubernetes", "Kubernetes"),
                ("delivery", "Delivery"),
            ):
                with TabPane(title, id=f"mon-{pane}"):
                    if pane == "queues":
                        with Horizontal(id="monitor-queue-tools"):
                            yield Input(
                                placeholder="Filter queues and streams", id="monitor-filter"
                            )
                            yield Button("Purge queue", id="monitor-purge", disabled=True)
                    yield DataTable(
                        id=f"monitor-{pane}-table", cursor_type="row", zebra_stripes=True
                    )
                    if pane == "queues":
                        yield Sparkline(id="monitor-queue-trend", summary_function=max)
                        yield Label(
                            "Select a queue to inspect it.", id="monitor-queue-info", markup=False
                        )
            with TabPane("Logs", id="mon-logs"):
                yield self.logs
            with TabPane("History", id="mon-history"):
                yield self.history
        yield ActivityLabel("", id="monitor-status", markup=False)

    def on_mount(self) -> None:
        self.set_interval(POLL_SECONDS, self.poll)

    def body_built(self) -> None:
        for pane, names in COLUMNS.items():
            self.table(pane).add_columns(*names)

    @property
    def pane(self) -> str:
        if not self.built:
            return "overview"
        return self.query_one(TabbedContent).active.removeprefix("mon-") or "overview"

    def table(self, pane: str) -> DataTable:
        return self.query_one(f"#monitor-{pane}-table", DataTable)

    def status(self, message: str, *, error: bool = False, working: bool = False) -> None:
        label = self.query_one("#monitor-status", ActivityLabel)
        if working:
            label.show_activity(terminal_text(message))
        else:
            label.update(terminal_text(message))
        label.set_class(error, "form-error")

    @after_build
    def open(self) -> None:
        if not self.display:
            return
        self.query_one("#monitor-refresh").focus()
        self.refresh_panel()

    @after_build
    def focus_filter(self) -> None:
        if self.display and self.pane == "queues":
            self.query_one("#monitor-filter", Input).focus()

    def suspend(self) -> None:
        """Stop background work when another view is shown."""
        self.cancel_refresh()
        if self.built:
            self.logs.stop()
            self.history.workers.cancel_group(self.history, "prometheus")

    def cancel_refresh(self) -> None:
        if self.pending is not None:
            self.pending.cancel()
            self.pending = None
            self.show_status(self.pane)

    def reset_connection(self) -> None:
        self.cancel_refresh()
        if not self.built:
            # The body is created from scratch on first use, so only plain state needs clearing.
            self.latest.clear()
            self.queue_rows.clear()
            self.queue_samples.clear()
            self.state_hint.clear()
            return
        self.logs.reset()
        self.history.reset()
        self.latest.clear()
        self.queue_rows.clear()
        self.queue_samples.clear()
        self.state_hint.clear()
        for pane in COLUMNS:
            self.table(pane).clear()
        for metric in self.query(MetricCard):
            metric.samples.clear()
            metric.display_sample(None)
        self.query_one("#monitor-overview-info", Label).update("Waiting for the broker…")
        self.query_one("#monitor-health-info", Label).update("")
        self.query_one("#monitor-filter", Input).value = ""
        self.update_queue_info()
        self.refresh_panel()

    def poll(self) -> None:
        if self.built and self.polling and self.pane not in {"logs", "history"}:
            self.refresh_panel()

    @on(TabbedContent.TabActivated, "#monitor-tabs")
    def change_panel(self) -> None:
        if not self.built:
            return
        self.burrow.refresh_bindings()
        if self.pane != "logs":
            self.logs.stop()
        if self.pane != "history":
            self.history.workers.cancel_group(self.history, "prometheus")
        if self.pane in {"logs", "history"}:
            self.cancel_refresh()
        self.refresh_panel()

    @on(Button.Pressed, "#monitor-refresh")
    def refresh_panel(self) -> None:
        if not self.built or not self.display:
            return
        pane = self.pane
        if pane == "logs":
            self.logs.open()
            self.status("")
            return
        if pane == "history":
            self.history.refresh_history()
            self.status("")
            return
        if self.pending is not None and not self.pending.is_finished:
            if self.pending_pane == pane:
                return
            self.pending.cancel()
        self.pending_pane = pane
        if pane not in self.latest:
            self.status("Loading metrics…", working=True)
        else:
            self.show_status(pane)
        self.pending = self.load_panel(pane, self.burrow.broker, self.burrow.tunnel)

    @on(Button.Pressed, "#monitor-pause")
    def toggle_polling(self) -> None:
        self.polling = not self.polling
        self.query_one("#monitor-pause", Button).label = "Pause" if self.polling else "Resume"
        self.show_status(self.pane)
        if self.polling:
            self.refresh_panel()

    def show_status(self, pane: str) -> None:
        freshness = self.latest.get(pane, "No samples yet")
        mode = f"Live · every {POLL_SECONDS}s" if self.polling else "Paused"
        self.status("  ·  ".join(filter(None, (mode, freshness, self.state_hint.get(pane)))))

    @work
    async def load_panel(
        self, pane: str, broker: Broker | DemoBroker, tunnel: Tunnel | None
    ) -> None:
        try:
            await self.load_metrics(pane, broker, tunnel)
        except (BrokerError, ValueError, KeyError, TypeError) as exc:
            message = (
                str(exc) if isinstance(exc, BrokerError) else "Unexpected monitoring response."
            )
            freshness = self.latest.get(pane)
            if freshness:
                message = f"{message}  ·  Last successful refresh {freshness}"
            self.state_hint[pane] = message
            if self.pane == pane:
                self.status(message, error=True)
            return
        self.latest[pane] = datetime.now().astimezone().strftime("%H:%M:%S")
        if self.pane == pane:
            self.show_status(pane)

    async def load_metrics(
        self, pane: str, broker: Broker | DemoBroker, tunnel: Tunnel | None
    ) -> None:
        self.state_hint.pop(pane, None)
        if pane == "kubernetes":
            profile = tunnel.profile if tunnel else None
            if profile is None:
                self.state_hint[pane] = "Available when connected through Kubernetes."
                return
            targets = dict.fromkeys(
                (profile.amqp_resource, profile.management_resource or profile.amqp_resource)
            )
            resources = [name for name in targets if name.partition("/")[0] in {"svc", "service"}]

            async def readiness_for(resource: str) -> str:
                try:
                    return await service_endpoints(profile, resource)
                except BrokerError, KeyError, TypeError, ValueError:
                    return f"{resource}: endpoint readiness unavailable"

            (pods, hint), readiness = await asyncio.gather(
                rabbitmq_pods(profile),
                asyncio.gather(*(readiness_for(resource) for resource in resources)),
            )
            scope = f"{profile.context} / {profile.namespace} · {profile.amqp_resource}"
            self.state_hint[pane] = "  ·  ".join(
                filter(None, (scope, hint if pods else "No matching pods.", *readiness))
            )
            rows = [
                (p.name, p.state, p.ready, str(p.restarts), p.cpu, p.memory, p.node) for p in pods
            ]
        elif pane == "overview":
            if isinstance(broker, Broker):
                data, nodes = await asyncio.gather(
                    broker.request("GET", "overview"),
                    broker.request("GET", "nodes"),
                    return_exceptions=True,
                )
                if isinstance(data, BaseException):
                    raise data
            else:
                data, nodes = demo_overview(), DEMO_NODES
            self.render_overview(data)
            health_profile = tunnel.profile if tunnel else None
            pods = ""
            if health_profile is not None:
                try:
                    pod_rows, _ = await rabbitmq_pods(health_profile)
                    ready = sum(
                        p.state == "Running"
                        and p.ready.partition("/")[0] == p.ready.partition("/")[2]
                        for p in pod_rows
                    )
                    pods = f"Pods ready {ready}/{len(pod_rows)}  ·  Restarts {sum(p.restarts for p in pod_rows)}"
                except BrokerError, KeyError, TypeError, ValueError:
                    pods = "Pod health unavailable"
            node_data = nodes if isinstance(nodes, list) else []
            for card, sample in zip(
                self.query("#monitor-node-metrics MetricCard"),
                node_samples(node_data),
                strict=True,
            ):
                if isinstance(card, MetricCard):
                    card.display_sample(sample)
            lines = [node_summary(node_data) if node_data else "Node health unavailable"]
            if pods:
                lines.append(pods)
            health = self.query_one("#monitor-health-info", Label)
            health.update("\n".join(lines))
            health.set_class(
                any(
                    node.get("mem_alarm")
                    or node.get("disk_free_alarm")
                    or node.get("running") is False
                    for node in node_data
                ),
                "form-error",
            )
            return
        elif pane == "queues":
            data = (
                await broker.management_list(
                    f"queues/{segment(broker.vhost)}", columns=QUEUE_COLUMNS
                )
                if isinstance(broker, Broker)
                else demo_queues(broker)
            )
            selected = self.selected_queue()
            self.queue_rows = {queue["name"]: queue for queue in data}
            self.sample_queues(selected["name"] if selected else None)
            self.render_queues()
            return
        elif pane == "delivery":
            rows, hint = await self.delivery_metrics(broker)
            self.state_hint[pane] = hint
        elif pane == "nodes":
            data = (
                await broker.request("GET", "nodes") if isinstance(broker, Broker) else DEMO_NODES
            )
            rows = [node_row(node) for node in data]
        elif pane == "connections":
            data = (
                await broker.management_list(f"vhosts/{segment(broker.vhost)}/connections")
                if isinstance(broker, Broker)
                else DEMO_CONNECTIONS
            )
            rows = [connection_row(connection) for connection in data]
        else:
            if isinstance(broker, Broker):
                vhost = segment(broker.vhost)
                data, native = await asyncio.gather(
                    broker.management_list(f"consumers/{vhost}"),
                    broker.management_list(f"stream/consumers/{vhost}"),
                    return_exceptions=True,
                )
                if isinstance(data, BaseException):
                    if isinstance(native, BaseException):
                        raise data
                    self.state_hint[pane] = f"AMQP consumers unavailable. {data}"
                    data = []
                if isinstance(native, BaseException):
                    self.state_hint[pane] = (
                        "Stream protocol consumers require Stream Management access."
                    )
                    native = []
            else:
                data, native = DEMO_CONSUMERS, []
            rows = [consumer_row(item) for item in data]
            rows.extend(consumer_row(item, native=True) for item in native)
        table = self.table(pane)
        previous_row = table.cursor_row
        table.clear()
        for row in rows:
            table.add_row(*(Text(terminal_text(value)) for value in row))
        if rows:
            table.move_cursor(row=min(previous_row, len(rows) - 1), scroll=False)
        if not rows and pane not in self.state_hint:
            self.state_hint[pane] = f"No {pane} visible to this connection."

    async def delivery_metrics(
        self, broker: Broker | DemoBroker
    ) -> tuple[list[tuple[str, ...]], str]:
        recent = (datetime.now(UTC) - timedelta(seconds=60)).isoformat(timespec="milliseconds")
        observations = [
            entry.delivery
            for entry in self.burrow.stream.entries
            if entry.origin == "Live capture" and entry.delivery.received >= recent
        ]
        counts = await asyncio.to_thread(observed_datasets, observations)
        hint = "Observed locally · last 60s, up to 500 batches"
        try:
            queues = (
                await broker.management_list(
                    f"queues/{segment(broker.vhost)}", columns="name,type,messages_ready"
                )
                if isinstance(broker, Broker)
                else demo_queues(broker)
            )
        except BrokerError:
            queues = []
            hint += " · Queue backlog unavailable"

        backlog: dict[tuple[str, str], int] = {}
        streams: dict[tuple[str, str], int] = {}
        for queue in queues:
            dataset = topology_dataset(queue["name"])
            if dataset is None:
                continue
            if queue.get("type") == "stream":
                streams[dataset] = streams.get(dataset, 0) + 1
            elif isinstance(queue.get("messages_ready"), int):
                backlog[dataset] = backlog.get(dataset, 0) + queue["messages_ready"]
        rows = []
        for dataset in sorted(counts.keys() | backlog.keys() | streams.keys()):
            batches, records, flagged = counts.get(dataset, (0, 0, 0))
            rows.append(
                (
                    " / ".join(dataset),
                    f"{batches / 60:.2f}",
                    f"{records / 60:.2f}",
                    number(flagged),
                    number(backlog.get(dataset)),
                    number(streams.get(dataset)),
                )
            )
        if not rows:
            hint += " · Start a delivery tap or stream read to observe batches"
        return rows, hint

    def render_overview(self, data: dict) -> None:
        totals = data.get("queue_totals", {})
        count = data.get("object_totals", {})
        values = (
            totals.get("messages_ready"),
            totals.get("messages_unacknowledged"),
            rate(data, "publish"),
            rate(data, "deliver_get"),
        )
        for (key, _, _), value in zip(METRICS, values, strict=True):
            self.query_one(f"#metric-{key}", MetricCard).display_sample(value)
        version = data.get("rabbitmq_version")
        label = f"RabbitMQ {version}" if version else "RabbitMQ"
        cluster = data.get("cluster_name") or self.burrow.broker.label
        objects = "  ·  ".join(
            f"{title} {number(count.get(key))}"
            for key, title in (
                ("queues", "Queues"),
                ("exchanges", "Exchanges"),
                ("connections", "Connections"),
                ("channels", "Channels"),
                ("consumers", "Consumers"),
            )
        )
        self.query_one("#monitor-overview-info", Label).update(
            f"{terminal_text(cluster)}  ·  {terminal_text(label)}\n{objects}\n"
            f"Ack {number(rate(data, 'ack'), rate=True)}/s  ·  "
            f"Redeliver {number(rate(data, 'redeliver'), rate=True)}/s"
        )
        if all(value is None for value in values):
            self.state_hint["overview"] = "RabbitMQ did not provide message statistics."

    @on(Input.Changed, "#monitor-filter")
    def filter_changed(self) -> None:
        self.render_queues()

    def selected_queue(self) -> dict | None:
        table = self.table("queues")
        if not table.row_count:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        return self.queue_rows.get(key) if key is not None else None

    def sample_queues(self, selected: str | None) -> None:
        now = monotonic()
        names = sorted(
            self.queue_rows,
            key=lambda name: (
                name != selected,
                -(self.queue_rows[name].get("messages_ready") or 0),
                name,
            ),
        )[:QUEUE_HISTORY_LIMIT]
        samples: dict[str, deque[tuple[float, int]]] = {}
        for name in names:
            queue = self.queue_rows[name]
            depth = queue.get("messages" if queue.get("type") == "stream" else "messages_ready")
            if isinstance(depth, int):
                history = self.queue_samples.get(name, deque(maxlen=60))
                # Manual refreshes should never skew the drain estimate.
                if not history or now - history[-1][0] >= POLL_SECONDS / 2:
                    history.append((now, depth))
                samples[name] = history
        self.queue_samples = samples

    def render_queues(self) -> None:
        table = self.table("queues")
        selection = self.selected_queue()
        selected = selection.get("name") if selection else None
        search = self.query_one("#monitor-filter", Input).value.casefold()
        queues = [
            row
            for name, row in self.queue_rows.items()
            if search in name.casefold() or search in row.get("type", "").casefold()
        ]
        health = {
            row["name"]: queue_health(row, list(self.queue_samples.get(row["name"], ())))
            for row in queues
        }
        queues.sort(
            key=lambda row: (
                -health[row["name"]][0],
                -(row.get("messages_ready") or 0),
                row["name"],
            )
        )
        keys = [item["name"] for item in queues]
        table.clear()
        for item in queues:
            row = [
                terminal_text(item["name"]),
                item.get("type", "—"),
                item.get("state", "—"),
                number(item.get("messages_ready")),
                number(item.get("messages_unacknowledged")),
                number(item.get("consumers")),
                number(rate(item, "publish"), rate=True),
                number(rate(item, "deliver_get"), rate=True),
                health[item["name"]][1],
            ]
            table.add_row(*(Text(terminal_text(value)) for value in row), key=item["name"])
        if selected in keys:
            table.move_cursor(row=keys.index(selected), scroll=False)
        self.update_queue_info()

    @on(DataTable.RowHighlighted, "#monitor-queues-table")
    def update_queue_info(self) -> None:
        queue = self.selected_queue()
        purge = self.query_one("#monitor-purge", Button)
        purge.disabled = (
            self.purging
            or not isinstance(self.burrow.broker, Broker)
            or self.burrow.broker.read_only
            or queue is None
            or queue.get("type") not in {"classic", "quorum"}
            or (self.burrow.broker.delivery_stream and topology_dataset(queue["name"]) is not None)
        )
        trend = self.query_one("#monitor-queue-trend", Sparkline)
        samples = list(self.queue_samples.get(queue["name"], ())) if queue else []
        trend.display = len(samples) > 1
        trend.data = [depth for _, depth in samples]
        if queue is None:
            summary = (
                "No matching queues." if self.queue_rows else "No queues reported for this vhost."
            )
        else:
            summary = (
                f"{terminal_text(queue['name'])}  ·  "
                f"Node {terminal_text(queue.get('node') or '—')}\n"
                f"Memory {bytes_value(queue.get('memory'))}  ·  "
                f"Policy {terminal_text(queue.get('policy') or '—')}  ·  "
                f"Redeliver {number(rate(queue, 'redeliver'), rate=True)}/s"
            )
            if queue.get("type") == "stream":
                args = queue.get("arguments") or {}
                policy = queue.get("effective_policy_definition") or {}
                age = args.get("x-max-age", policy.get("max-age")) or "—"
                limit = args.get("x-max-length-bytes", policy.get("max-length-bytes"))
                summary += (
                    f"\nRetention · max age {terminal_text(age)} · max size {bytes_value(limit)}"
                )
            if samples:
                title = (
                    "Retained messages" if queue.get("type") == "stream" else "Ready message trend"
                )
                estimate = drain_time(samples) if queue.get("type") != "stream" else ""
                summary += f"\n{title} · {number(samples[-1][1])}"
                if estimate and queue.get("consumers"):
                    summary += f" · {estimate}"
        self.query_one("#monitor-queue-info", Label).update(summary)

    @on(Button.Pressed, "#monitor-purge")
    def confirm_purge(self) -> None:
        broker, queue = self.burrow.broker, self.selected_queue()
        if (
            not isinstance(broker, Broker)
            or broker.read_only
            or queue is None
            or self.purging
            or queue.get("type") not in {"classic", "quorum"}
            or (broker.delivery_stream and topology_dataset(queue["name"]) is not None)
        ):
            return
        name = queue["name"]

        def confirmed(accept: bool | None) -> None:
            if accept and self.burrow.broker is broker and not self.purging:
                self.purging = True
                self.update_queue_info()
                self.purge(broker, name)

        self.app.push_screen(
            Question(
                "Purge production queue?" if broker.production_risk else "Purge ready messages?",
                f"{terminal_text(name)} · {terminal_text(broker.label)}\n"
                "All ready messages will be permanently deleted. Unacknowledged deliveries "
                "remain with their consumers.",
                "Purge queue",
            ),
            confirmed,
        )

    @work
    async def purge(self, broker: Broker, name: str) -> None:
        started = monotonic()
        try:
            await broker.purge_queue(name)
        except BrokerError as exc:
            self.notify(str(exc), title="Purge could not be confirmed", severity="error")
        else:
            self.burrow.notify(
                f"Purged ready messages from {terminal_text(name)}.",
                title="Queue purge",
                event=NotificationEvent.DONE,
                duration=monotonic() - started,
                markup=False,
            )
        finally:
            self.purging = False
            self.update_queue_info()
            if self.pending is not None and self.pending_pane == "queues":
                self.pending.cancel()
                self.pending = None
            self.refresh_panel()


def node_summary(nodes: list[dict]) -> str:
    if not nodes:
        return "No node health reported"
    running = [node["running"] for node in nodes if isinstance(node.get("running"), bool)]
    readiness = f"{sum(running)}/{len(nodes)}" if len(running) == len(nodes) else "—"
    details = [f"Nodes running {readiness}"]
    for key, title in (("mem_alarm", "Memory alarms"), ("disk_free_alarm", "Disk alarms")):
        flags = [node[key] for node in nodes if isinstance(node.get(key), bool)]
        count = sum(flags)
        display = str(count) if len(flags) == len(nodes) else f"at least {count}" if count else "—"
        details.append(f"{title} {display}")
    memory = [node["mem_used"] for node in nodes if isinstance(node.get("mem_used"), int)]
    disk = [node["disk_free"] for node in nodes if isinstance(node.get("disk_free"), int)]
    resources = f"Memory used {bytes_value(sum(memory)) if len(memory) == len(nodes) else '—'}  ·  "
    resources += f"Lowest free disk {bytes_value(min(disk)) if len(disk) == len(nodes) else '—'}"
    return "  ·  ".join(details) + "\n" + resources


def node_samples(
    nodes: list[dict],
) -> tuple[float | None, float | None, float | None, float | None]:
    if not nodes:
        return None, None, None, None
    memory = [node["mem_used"] for node in nodes if isinstance(node.get("mem_used"), int)]
    disk = [node["disk_free"] for node in nodes if isinstance(node.get("disk_free"), int)]
    running = [node["running"] for node in nodes if isinstance(node.get("running"), bool)]
    alarms = [
        node[key]
        for node in nodes
        for key in ("mem_alarm", "disk_free_alarm")
        if isinstance(node.get(key), bool)
    ]
    return (
        sum(memory) / 1048576 if len(memory) == len(nodes) else None,
        min(disk) / 1073741824 if len(disk) == len(nodes) else None,
        sum(running) if len(running) == len(nodes) else None,
        sum(alarms) if len(alarms) == 2 * len(nodes) else None,
    )


def node_row(node: dict) -> tuple[str, ...]:
    uptime = node.get("uptime")
    duration = "—" if uptime is None else f"{uptime // 86_400_000}d {uptime // 3_600_000 % 24}h"
    return (
        node.get("name", "—"),
        alarm_state(node),
        f"{bytes_value(node.get('mem_used'))} / {bytes_value(node.get('mem_limit'))}",
        bytes_value(node.get("disk_free")),
        f"{number(node.get('fd_used'))} / {number(node.get('fd_total'))}",
        duration,
    )


def connection_row(connection: dict) -> tuple[str, ...]:
    return (
        connection.get("name", "—"),
        connection.get("user", "—"),
        connection.get("protocol", "—"),
        connection.get("state", "—"),
        number(connection.get("channels")),
        connection.get("node", "—"),
    )


def consumer_row(consumer: dict, *, native: bool = False) -> tuple[str, ...]:
    queue = consumer.get("queue") or consumer.get("stream") or "—"
    if isinstance(queue, dict):
        queue = queue.get("name", "—")
    channel = consumer.get("channel_details") or consumer.get("connection_details") or {}
    active = consumer.get("active")
    ack = consumer.get("ack_required")
    tag = consumer.get("consumer_tag", consumer.get("subscription_id", "—"))
    return (
        queue,
        str(tag),
        "Stream" if native else "AMQP",
        consumer.get("activity_status")
        or ("Active" if active else "Waiting" if active is False else "—"),
        "Yes" if ack else "No" if ack is False else "—",
        number(consumer.get("credits") if native else consumer.get("prefetch_count")),
        channel.get("connection_name")
        or channel.get("name")
        or consumer.get("connection_name")
        or "—",
    )


def demo_overview() -> dict:
    tick = int(datetime.now().timestamp() // POLL_SECONDS) % 11
    return {
        "cluster_name": "Burrow demo cluster",
        "queue_totals": {"messages_ready": 26 + tick * 2, "messages_unacknowledged": 4 + tick % 3},
        "object_totals": {
            "queues": 3,
            "exchanges": 3,
            "connections": 1,
            "channels": 1,
            "consumers": 1,
        },
        "message_stats": {
            f"{name}_details": {"rate": value + tick % 5}
            for name, value in (("publish", 32), ("deliver_get", 29), ("ack", 27), ("redeliver", 0))
        },
    }


def demo_queues(broker: DemoBroker) -> list[dict]:
    return [
        {
            "name": source.name,
            "type": source.exchange_type,
            "state": "running",
            "messages_ready": source.ready,
            "messages_unacknowledged": 3 if source.consumers else 0,
            "consumers": source.consumers,
            "node": "rabbit@demo-0",
            "memory": 289_324,
            "message_stats": {
                "publish_details": {"rate": 5.4},
                "deliver_get_details": {"rate": 4.3},
            },
        }
        for source in broker.sources
        if source.kind != "Exchange"
    ]


DEMO_NODES = [
    {
        "name": "rabbit@demo-0",
        "running": True,
        "mem_used": 180_000_000,
        "mem_limit": 750_000_000,
        "disk_free": 22_907_000_000,
        "fd_used": 37,
        "fd_total": 4096,
        "uptime": 175_200_000,
    }
]
DEMO_CONNECTIONS = [
    {
        "name": "ledger-worker",
        "user": "demo",
        "protocol": "AMQP 0-9-1",
        "state": "running",
        "channels": 1,
        "node": "rabbit@demo-0",
    }
]
DEMO_CONSUMERS = [
    {
        "queue": {"name": "ledger.invoices"},
        "consumer_tag": "ledger-sync",
        "active": True,
        "ack_required": True,
        "prefetch_count": 32,
        "channel_details": {"connection_name": "ledger-worker"},
    }
]
