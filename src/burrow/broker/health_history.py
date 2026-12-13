from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Label, Select, Sparkline

from burrow.broker.client import Broker, BrokerError
from burrow.broker.prometheus import METRICS, WINDOWS, history

if TYPE_CHECKING:
    from burrow.app import BurrowApp


class HealthHistory(Vertical):
    def compose(self) -> ComposeResult:
        with Horizontal(classes="toolbar"):
            yield Select(
                [(metric.label, key) for key, metric in METRICS.items()],
                value="ready",
                allow_blank=False,
                id="health-metric",
            )
            yield Select(WINDOWS, value=3600, allow_blank=False, id="health-window")
            yield Button("Refresh chart", id="health-query")
        yield Label("Microcharts from Prometheus", id="health-history-title")
        yield Sparkline(id="health-chart", summary_function=max)
        yield Label("", id="health-history-summary", markup=False)

    def reset(self) -> None:
        self.workers.cancel_group(self, "prometheus")
        self.query_one(Sparkline).data = []
        self.query_one("#health-history-summary", Label).update("")

    @on(Select.Changed)
    @on(Button.Pressed, "#health-query")
    @work(exclusive=True, group="prometheus")
    async def refresh_history(self) -> None:
        app = cast("BurrowApp", self.app)
        if not app.monitor.display or app.monitor.pane != "history":
            return
        broker = app.broker
        summary = self.query_one("#health-history-summary", Label)
        chart = self.query_one(Sparkline)
        chart.data = []
        if not isinstance(broker, Broker) or not broker.prometheus_url:
            summary.update(
                "Set the Prometheus URL and RabbitMQ job in the active connection profile and reconnect. "
                "Live Management metrics are in Health."
            )
            return
        metric = self.query_one("#health-metric", Select).value
        window = self.query_one("#health-window", Select).value
        if not isinstance(metric, str) or not isinstance(window, int):
            return
        spec = METRICS[metric]
        self.query_one("#health-history-title", Label).update(f"{spec.label} · Prometheus")
        summary.update("Loading historical samples…")
        try:
            points = await history(broker.prometheus_url, broker.prometheus_job, metric, window)
        except (BrokerError, ValueError) as exc:
            summary.update(str(exc))
            return
        if app.broker is not broker:
            return
        if not points:
            summary.update(
                "No samples in this range. Check the job, scrape targets, and available metrics."
            )
            return
        values = [value for _, value in points]
        chart.data = values
        labels = [
            datetime.fromtimestamp(ts, UTC).strftime("%d %b %H:%M UTC")
            for ts, _ in (points[0], points[-1])
        ]
        unit = spec.suffix
        summary.update(
            f"{labels[0]} → {labels[1]} · {len(points)} samples\n"
            f"Latest {values[-1]:,.1f}{unit} · Min {min(values):,.1f}{unit} · Max {max(values):,.1f}{unit}"
        )
