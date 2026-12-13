"""Run a bounded assertion on live exchange or native stream traffic."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Literal

from burrow.broker.client import Broker, BrokerError, DemoBroker, segment
from burrow.core.masking import MaskRule
from burrow.core.models import Delivery, Source
from burrow.query.engine import QueryMessage
from burrow.watches.core import Condition, matches

DEFAULT_COUNT = 1
DEFAULT_TIMEOUT = 30
MAX_DELIVERIES = 100
MAX_MATCH_COUNT = 100
STARTUP_TIMEOUT = 15


@dataclass(frozen=True)
class Assertion:
    kind: Literal["Stream", "Exchange"]
    name: str
    condition: Condition
    count: int = DEFAULT_COUNT
    timeout: float = DEFAULT_TIMEOUT
    binding: str | None = None
    offset: str = "next"
    confirm_tap: bool = False

    def validate(self, *, max_timeout: float = 300) -> None:
        if (
            self.kind not in {"Stream", "Exchange"}
            or not self.name
            or len(self.name.encode()) > 255
        ):
            raise ValueError("Choose a named exchange or stream.")
        if type(self.count) is not int or not 1 <= self.count <= MAX_MATCH_COUNT:
            raise ValueError(f"Choose a match count from 1 to {MAX_MATCH_COUNT}.")
        if not 0 < self.timeout <= max_timeout:
            raise ValueError(f"Choose a positive timeout of at most {max_timeout:g} seconds.")
        if self.offset not in {"first", "last", "next"}:
            raise ValueError("Choose the first, last or next stream position.")
        if self.kind == "Stream" and (self.binding is not None or self.confirm_tap):
            raise ValueError("Binding and tap confirmation apply to exchanges.")
        if self.kind == "Exchange":
            if self.offset != "next":
                raise ValueError("Stream positions apply to native streams.")
            if self.binding is not None and len(self.binding.encode()) > 255:
                raise ValueError("Enter a binding key of up to 255 bytes.")
            if not self.confirm_tap:
                raise ValueError("Confirm the tap before creating a temporary exchange binding.")


@dataclass(frozen=True)
class AssertionResult:
    outcome: Literal["pass", "fail", "error"]
    reason: str
    matched: int = 0
    received: int = 0

    @property
    def exit_code(self) -> int:
        return {"pass": 0, "fail": 1, "error": 2}[self.outcome]


class Finished(Exception):
    def __init__(self, result: AssertionResult) -> None:
        self.result = result


async def resolve_source(broker: Broker | DemoBroker, request: Assertion) -> Source:
    if request.kind == "Exchange" and (broker.read_only or broker.production_risk):
        raise ValueError("Exchange taps require a writable, non-production profile.")
    if isinstance(broker, Broker):
        if request.kind == "Exchange":
            overview = await broker.request("GET", "overview")
            cluster = overview.get("cluster_name", "")
            if not isinstance(cluster, str) or "prod" in cluster.casefold():
                raise ValueError("Exchange taps require a writable, non-production profile.")
        resources = "exchanges" if request.kind == "Exchange" else "queues"
        data = await broker.request(
            "GET", f"{resources}/{segment(broker.vhost)}/{segment(request.name)}"
        )
        exchange_type = data.get("type")
    else:
        exchange_type = next(
            (
                source.exchange_type
                for source in await broker.topology()
                if source.kind == request.kind and source.name == request.name
            ),
            None,
        )
    if request.kind == "Stream":
        if exchange_type != "stream":
            raise ValueError("Choose a native RabbitMQ stream.")
        return Source("Stream", request.name, "stream", offset=request.offset)
    if not isinstance(exchange_type, str):
        raise ValueError("Choose an exchange visible in the current virtual host.")
    if exchange_type == "direct" and request.binding is None:
        raise ValueError("Supply an explicit binding key for a direct exchange.")
    return Source(
        "Exchange",
        request.name,
        exchange_type,
        routing_key="#" if request.binding is None else request.binding,
    )


async def run_assertion(
    broker: Broker | DemoBroker,
    request: Assertion,
    masks: tuple[MaskRule, ...] = (),
    *,
    ready: Callable[[], Awaitable[None]] | None = None,
) -> AssertionResult:
    request.validate()
    received = matched = 0
    try:
        async with AsyncExitStack() as resources:
            startup = asyncio.timeout(STARTUP_TIMEOUT)
            try:
                async with startup:
                    source = await resolve_source(broker, request)
                    reader = (
                        broker.stream(source, ack_stream=False, prefetch=MAX_DELIVERIES)
                        if source.kind == "Stream"
                        else broker.stream(source)
                    )
                    consume = await resources.enter_async_context(reader)
                    if ready is not None:
                        await ready()
            except TimeoutError:
                return AssertionResult(
                    "error", "startup_timeout" if startup.expired() else "broker_unavailable"
                )

            async def receive(delivery: Delivery) -> None:
                nonlocal received, matched
                received += 1
                if await asyncio.to_thread(
                    matches,
                    QueryMessage(received, source, broker.vhost, delivery),
                    (request.condition,),
                    masks,
                ):
                    matched += 1
                    if matched == request.count:
                        raise Finished(AssertionResult("pass", "matched", matched, received))
                if received >= MAX_DELIVERIES:
                    raise Finished(AssertionResult("error", "delivery_limit", matched, received))

            deadline = asyncio.timeout(request.timeout)
            try:
                async with deadline:
                    await consume(receive)
            except Finished as done:
                return done.result
            except TimeoutError:
                if deadline.expired():
                    return AssertionResult("fail", "timeout", matched, received)
                raise
            return AssertionResult("error", "source_ended", matched, received)
    except BrokerError, OSError:
        return AssertionResult("error", "broker_unavailable", matched, received)
