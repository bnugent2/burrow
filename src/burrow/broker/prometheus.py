"""Bounded, job-scoped historical queries for RabbitMQ metrics."""

from __future__ import annotations

import json
from dataclasses import dataclass
from math import isfinite
from time import time
from urllib.parse import urlsplit

import httpx

from burrow.broker.client import BrokerError


@dataclass(frozen=True)
class Metric:
    label: str
    suffix: str
    expression: str


METRICS = {
    "ready": Metric("Ready messages", "", "sum(rabbitmq_queue_messages_ready{scope})"),
    "unacked": Metric("Unacknowledged messages", "", "sum(rabbitmq_queue_messages_unacked{scope})"),
    "publish": Metric(
        "Publish rate", "/s", "sum(rate(rabbitmq_global_messages_received_total{scope}[5m]))"
    ),
    "deliver": Metric(
        "Delivery rate", "/s", "sum(rate(rabbitmq_global_messages_delivered_total{scope}[5m]))"
    ),
    "memory": Metric(
        "Resident memory", " MiB", "sum(rabbitmq_process_resident_memory_bytes{scope}) / 1048576"
    ),
    "disk": Metric(
        "Lowest node free disk",
        " GiB",
        "min(rabbitmq_disk_space_available_bytes{scope}) / 1073741824",
    ),
    "targets": Metric("Healthy scrape targets", "", "sum(up{scope})"),
}
WINDOWS = (("15 minutes", 900), ("1 hour", 3600), ("6 hours", 21600), ("24 hours", 86400))


def validate_prometheus(endpoint: str, job: str) -> None:
    if not endpoint and not job:
        return
    parts = urlsplit(endpoint)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
        or not endpoint.isprintable()
    ):
        raise ValueError(
            "Enter a Prometheus HTTP or HTTPS base URL without credentials or a query."
        )
    _ = parts.port
    if not job.strip() or not job.isprintable() or len(job) > 160:
        raise ValueError("Enter the Prometheus job for this RabbitMQ deployment.")


async def history(endpoint: str, job: str, metric: str, seconds: int) -> list[tuple[float, float]]:
    validate_prometheus(endpoint, job)
    if not endpoint or metric not in METRICS or seconds not in {window for _, window in WINDOWS}:
        raise ValueError("Choose a configured Prometheus endpoint, metric and time range.")
    scope = "{job=" + json.dumps(job, ensure_ascii=False) + "}"
    expression = METRICS[metric].expression.replace("{scope}", scope)
    end = int(time())
    try:
        async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
            response = await client.get(
                f"{endpoint.rstrip('/')}/api/v1/query_range",
                params={
                    "query": expression,
                    "start": end - seconds,
                    "end": end,
                    "step": max(15, seconds // 120),
                    "timeout": "7s",
                },
            )
            response.raise_for_status()
            data = response.json()
        if data["status"] != "success" or data["data"]["resultType"] != "matrix":
            raise ValueError("Expected a Prometheus range response.")
        series = data["data"]["result"]
        if not series:
            return []
        samples = [(float(ts), float(value)) for ts, value in series[0]["values"]]
        return [(ts, value) for ts, value in samples if isfinite(ts) and isfinite(value)]
    except httpx.HTTPError, KeyError, TypeError, ValueError, IndexError:
        raise BrokerError(
            "Prometheus history is unavailable. Check the endpoint and query permissions."
        ) from None
