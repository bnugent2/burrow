"""Discover, inspect and replay dead letters without acknowledging unconfirmed moves."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from hashlib import sha256
from time import monotonic
from typing import Any

from aio_pika.abc import AbstractIncomingMessage
from aiormq.exceptions import AMQPError, ChannelInvalidStateError

from burrow.broker.client import Broker, BrokerError, DemoBroker, incoming_delivery, segment
from burrow.core.masking import MaskRule
from burrow.core.models import Delivery, Source, source_scope
from burrow.query.engine import QueryMessage, project
from burrow.routing.core import (
    binding_result,
    dry_run,
    effective_arguments,
    load_snapshot,
    policy_definition,
)

MAX_SAMPLE = 100
MAX_CAPTURE_BYTES = 8 * 1024 * 1024
DEFAULT_REPLAY_RATE = 5
QUEUE_TYPES = {"classic", "quorum"}
REPLAY_PROPERTIES = {
    "app_id",
    "content_type",
    "content_encoding",
    "correlation_id",
    "delivery_mode",
    "message_id",
    "priority",
    "reply_to",
    "timestamp",
    "type",
}


@dataclass(frozen=True)
class Death:
    reason: str | None = None
    queue: str | None = None
    exchange: str | None = None
    keys: tuple[str, ...] = ()

    @property
    def route(self) -> tuple[str, str] | None:
        return (
            (self.exchange, self.keys[0])
            if self.exchange is not None and len(self.keys) == 1
            else None
        )


def latest_death(headers: Any) -> Death:
    if not isinstance(headers, dict) or not isinstance(entries := headers.get("x-death"), list):
        return Death()
    if not entries or not isinstance(entry := entries[0], dict):
        return Death()
    reason, queue, exchange, keys = (
        entry.get(field) for field in ("reason", "queue", "exchange", "routing-keys")
    )
    return Death(
        reason if isinstance(reason, str) else None,
        queue if isinstance(queue, str) else None,
        exchange if isinstance(exchange, str) else None,
        tuple(dict.fromkeys(keys))
        if isinstance(keys, list) and all(isinstance(key, str) for key in keys)
        else (),
    )


def scope_for(broker: Broker | DemoBroker) -> str:
    return source_scope(broker.identity, Source("Virtual host", broker.vhost))


def arguments(queue: dict, topology: dict) -> dict:
    return {
        **policy_definition(topology, "policies", queue.get("policy")),
        **effective_arguments(queue, topology),
    }


def discover(topology: dict, marked: Iterable[str] = ()) -> dict[str, tuple[str, ...]]:
    queues = {row["name"]: row for row in topology["queues"] if row.get("type") in QUEUE_TYPES}
    exchanges = {row["name"]: row for row in topology["exchanges"]}
    bindings: dict[str, list[dict]] = defaultdict(list)
    for binding in topology["bindings"]:
        bindings[binding["source"]].append(binding)
    found: dict[str, set[str]] = defaultdict(set)
    for marked_queue in marked:
        if marked_queue in queues:
            found[marked_queue].add("Manually marked")
    for source, queue in queues.items():
        args = arguments(queue, topology)
        start = args.get("dead-letter-exchange")
        if not isinstance(start, str):
            continue
        route = args.get("dead-letter-routing-key")
        if start == "":
            if isinstance(route, str) and route in queues:
                found[route].add(source)
            continue
        pending, visited = [start], set()
        while pending:
            exchange = pending.pop()
            if exchange in visited:
                continue
            visited.add(exchange)
            resource = exchanges.get(exchange, {})
            alternate = arguments(resource, topology).get("alternate-exchange")
            if isinstance(alternate, str) and alternate:
                pending.append(alternate)
            kind = resource.get("type")
            for row in bindings[exchange]:
                if (
                    isinstance(route, str)
                    and kind in {"direct", "topic"}
                    and not binding_result(
                        kind,
                        row.get("routing_key", ""),
                        route,
                        {},
                        {},
                    )[0]
                ):
                    continue
                target = row["destination"]
                if row["destination_type"] == "exchange":
                    pending.append(target)
                elif target in queues:
                    found[target].add(source)
    return {name: tuple(sorted(sources)) for name, sources in sorted(found.items())}


@dataclass(frozen=True)
class ReplayDelivery(Delivery):
    amqp_headers: dict


def capture_delivery(message: AbstractIncomingMessage) -> Delivery:
    item = incoming_delivery(message)
    return ReplayDelivery(
        item.received,
        item.exchange,
        item.routing_key,
        item.body,
        item.properties,
        dict(message.headers),
    )


async def sample(broker: Broker | DemoBroker, name: str, limit: int) -> tuple[Delivery, ...]:
    if not name or not 1 <= limit <= MAX_SAMPLE:
        raise ValueError(f"Choose a queue and a sample from 1 to {MAX_SAMPLE}.")
    if broker.read_only:
        raise BrokerError("This connection profile is read-only.")
    if isinstance(broker, Broker):
        queue = await broker.request("GET", f"queues/{segment(broker.vhost)}/{segment(name)}")
        if queue.get("type") not in QUEUE_TYPES:
            raise BrokerError("Choose a classic or quorum queue.")
        deliveries = await broker.snapshot(
            Source("Queue", name),
            limit,
            max_body_bytes=MAX_CAPTURE_BYTES,
            capture=capture_delivery,
        )
    else:
        source = next(
            (
                item
                for item in await broker.topology()
                if item.kind == "Queue" and item.name == name
            ),
            None,
        )
        if source is None:
            raise BrokerError("Choose a queue in the simulator.")
        async with broker.export_messages(source, limit, 1) as (_, entries):
            deliveries = [entry async for entry in entries]
    if (
        sum(len(item.body) + len(item.properties.encode()) for item in deliveries)
        > MAX_CAPTURE_BYTES
    ):
        raise BrokerError("Reduce the sample size to stay within 8 MiB.")
    return tuple(deliveries)


def inspect(
    deliveries: tuple[Delivery, ...],
    name: str,
    vhost: str,
    rules: tuple[MaskRule, ...],
    *,
    include_content: bool = False,
) -> list[tuple[Death, dict]]:
    rows: list[tuple[Death, dict]] = []
    for index, delivery in enumerate(deliveries, 1):
        projected = delivery if include_content else replace(delivery, body=b"")
        row = project(QueryMessage(index, Source("Queue", name), vhost, projected), rules)
        row.pop("payload_json")
        if row["decoded_text"] is not None:
            row["decoded_text"] = row["decoded_text"][:2048]
        if row["payload_size"] is not None:
            row["payload_size"] = len(delivery.body)
        rows.append(
            (latest_death(json.loads(row["headers"]) if row["headers"] is not None else None), row)
        )
    return rows


def group(deaths: Iterable[Death]) -> list[tuple[Death, list[int]]]:
    groups: dict[Death, list[int]] = defaultdict(list)
    for index, death in enumerate(deaths, 1):
        groups[death].append(index)
    return list(groups.items())


@dataclass(frozen=True)
class ReplayItem:
    number: int
    delivery: Delivery
    exchange: str
    key: str


def replay_items(
    deliveries: tuple[Delivery, ...],
    deaths: Iterable[Death],
    selected: Iterable[int],
    route: tuple[str, str] | None,
) -> tuple[ReplayItem, ...]:
    numbers = tuple(dict.fromkeys(selected))
    if not numbers or len(numbers) > MAX_SAMPLE:
        raise ValueError("Select one or more sampled messages.")
    metadata = tuple(deaths)
    result = []
    for number in numbers:
        if type(number) is not int or not 1 <= number <= len(deliveries):
            raise ValueError("A selected message is outside this sample.")
        target = route or metadata[number - 1].route
        if target is None:
            raise ValueError(
                "Choose a destination when the original route is missing or ambiguous."
            )
        if any(len(value.encode()) > 255 for value in target):
            raise ValueError("Exchange and routing key must be at most 255 bytes.")
        result.append(ReplayItem(number, deliveries[number - 1], *target))
    return tuple(result)


def replay_properties(delivery: Delivery) -> dict:
    properties = {
        key: value
        for key, value in delivery.metadata.items()
        if key in REPLAY_PROPERTIES and value is not None
    }
    if isinstance(stamp := properties.get("timestamp"), str):
        properties["timestamp"] = datetime.fromisoformat(stamp)
    headers = (
        delivery.amqp_headers
        if isinstance(delivery, ReplayDelivery)
        else delivery.metadata.get("headers")
    )
    if isinstance(headers, dict):
        properties["headers"] = {
            key: value
            for key, value in headers.items()
            if key not in {"CC", "BCC", "x-death", "x-delivery-count", "x-acquired-count"}
            and not key.startswith(("x-first-death-", "x-last-death-"))
        }
    return properties


def fingerprint(delivery: Delivery) -> bytes:
    props = {key: value for key, value in delivery.metadata.items() if key != "redelivered"}
    if isinstance(headers := props.get("headers"), dict):
        props["headers"] = {
            key: value
            for key, value in headers.items()
            if key not in {"x-acquired-count", "x-delivery-count"}
        }
    data = json.dumps([delivery.exchange, delivery.routing_key, props], sort_keys=True).encode()
    digest = sha256(data)
    digest.update(delivery.body)
    return digest.digest()


def preview(topology: dict, items: tuple[ReplayItem, ...]) -> dict[int, list[str]]:
    return {
        item.number: dry_run(
            topology, item.exchange, item.key, replay_properties(item.delivery).get("headers", {})
        ).destinations
        for item in items
    }


def move_problem(topology: dict, name: str) -> str | None:
    queue = next((entry for entry in topology["queues"] if entry["name"] == name), None)
    if not queue or queue.get("type") not in QUEUE_TYPES:
        return "Move requires a visible classic or quorum queue."
    policy = arguments(queue, topology)
    if queue.get("type") == "quorum" and policy.get("delivery-limit") != -1:
        return "Move is unavailable with a quorum delivery limit. Use Copy."
    if (
        topology.get("unavailable")
        or queue.get("durable") is not True
        or queue.get("auto_delete")
        or queue.get("exclusive")
        or {"message-ttl", "expires", "max-length", "max-length-bytes"} & policy.keys()
    ):
        return "Move requires a durable queue without expiration or length limits and with visible policy data. Use Copy."
    return None


@dataclass(frozen=True)
class ReplayResult:
    number: int
    status: str


async def replay(
    broker: Broker | DemoBroker,
    name: str,
    items: tuple[ReplayItem, ...],
    *,
    move: bool = False,
    rate: float = DEFAULT_REPLAY_RATE,
    report: Callable[[ReplayResult], None] | None = None,
    production_confirmed: bool = False,
    stop: asyncio.Event | None = None,
) -> list[ReplayResult]:
    if not items or len(items) > MAX_SAMPLE or not 0.01 <= rate <= 100:
        raise ValueError("Select up to 100 messages and use a rate from 0.01 to 100 messages/s.")
    if broker.read_only:
        raise BrokerError("This connection profile is read-only.")
    if broker.production_risk and not production_confirmed:
        raise BrokerError("The active broker requires production confirmation.")
    results: list[ReplayResult] = []
    next_send = 0.0

    def record(number: int, status: str) -> None:
        outcome = ReplayResult(number, status)
        results.append(outcome)
        if report is not None:
            report(outcome)

    async def send(item: ReplayItem, original=None) -> None:
        nonlocal next_send
        delay = max(0, next_send - monotonic())
        if stop is None:
            await asyncio.sleep(delay)
        elif not stop.is_set() and delay:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), delay)
        if stop is not None and stop.is_set():
            record(item.number, "Skipped · replay stopped")
            return
        next_send = monotonic() + 1 / rate
        try:
            props = replay_properties(item.delivery)
            if move:
                props["delivery_mode"] = 2
            await broker.publish(item.exchange, item.key, item.delivery.body, props)
        except BrokerError, ValueError, TypeError, OverflowError:
            record(item.number, "Unconfirmed · original retained")
            return
        if original is None:
            record(item.number, "Copied · original retained")
            return
        try:
            await original.ack()
        except AMQPError, ChannelInvalidStateError, OSError:
            record(item.number, "Copy confirmed · original acknowledgement uncertain")
        else:
            record(item.number, "Moved · copy confirmed")

    if not move:
        for item in items:
            await send(item)
        return results
    if not isinstance(broker, Broker):
        raise BrokerError("Move is unavailable in the simulator.")
    topology = await load_snapshot(broker)
    if problem := move_problem(topology, name):
        raise BrokerError(problem)
    outstanding: dict[bytes, deque[ReplayItem]] = defaultdict(deque)
    for item in items:
        outstanding[fingerprint(item.delivery)].append(item)
    try:
        held_bytes = 0
        async with broker.queue_reader(Source("Queue", name)) as queue:
            for _ in range(MAX_SAMPLE):
                if not outstanding or (stop is not None and stop.is_set()):
                    break
                original = await queue.get(fail=False, timeout=5)
                if original is None:
                    break
                held_bytes += len(original.body)
                if held_bytes > MAX_CAPTURE_BYTES:
                    break
                key = fingerprint(incoming_delivery(original))
                if selected := outstanding.get(key):
                    item = selected.popleft()
                    if not selected:
                        del outstanding[key]
                    if original.expiration is not None:
                        record(item.number, "Skipped · original has a message TTL")
                    else:
                        await send(item, original)
    except AMQPError, ChannelInvalidStateError, OSError:
        # Closing the dedicated consumer connection releases unsettled deliveries.
        for item in items:
            if item.number not in {result.number for result in results}:
                record(item.number, "Interrupted · original acknowledgement absent or uncertain")
    else:
        for selected in outstanding.values():
            for item in selected:
                record(
                    item.number,
                    "Skipped · replay stopped"
                    if stop is not None and stop.is_set()
                    else "Unavailable · no matching delivery in the bounded scan",
                )
    return sorted(results, key=lambda item: item.number)
