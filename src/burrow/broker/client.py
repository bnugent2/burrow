from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

import aio_pika
import httpx
from aiormq import spec
from aiormq.exceptions import AMQPError, ChannelInvalidStateError, DeliveryError, PublishError

from burrow.core.models import Delivery, Source, capture_time
from burrow.publish.delivery_stream import topology_dataset

Receive = Callable[[Delivery], Awaitable[None]]


class BrokerError(Exception):
    pass


STATUS_ADVICE = {
    401: "Check the username and password, or the credentials Secret on a Kubernetes profile.",
    403: "The user needs a management tag and permission on this vhost.",
    404: "The vhost may not exist, or the URL points at something other than RabbitMQ.",
    502: "A proxy or the broker is unavailable. Check that the broker pods are Ready.",
    503: "The broker is unavailable. Check that the broker pods are Ready.",
    504: "The broker did not answer in time. Check that the broker pods are Ready.",
}


def status_failure(status: int) -> str:
    return " ".join(
        part
        for part in (f"Management API returned HTTP {status}.", STATUS_ADVICE.get(status, ""))
        if part
    )


def request_failure(exc: httpx.RequestError | ValueError) -> str:
    text = str(exc).lower()
    if isinstance(exc, ValueError):
        return (
            "The reply was not Management API JSON. The URL or port may point at another "
            "service. Use the management port, usually 15672."
        )
    if isinstance(exc, httpx.TimeoutException):
        return (
            "The Management API did not answer within 8 seconds. Check that the broker is "
            "healthy and that the port is the management port, not AMQP."
        )
    if "certificate" in text:
        return (
            "TLS certificate verification failed. Kubernetes port forwards connect to "
            "127.0.0.1, which broker certificates do not cover: use an http:// URL with the "
            "plain management port, usually 15672. For a direct connection, check the "
            "certificate and hostname."
        )
    if "wrong_version_number" in text or "wrong version" in text:
        return (
            "That port does not speak TLS. Use an http:// URL, or the TLS management port, "
            "usually 15671, with https://."
        )
    if isinstance(exc, httpx.RemoteProtocolError):
        return (
            "That port did not answer as plain HTTP and may expect TLS. Use https:// with the "
            "TLS management port, usually 15671, or the plain port, usually 15672, with http://."
        )
    if isinstance(exc, httpx.ConnectError):
        return (
            "Could not connect to the Management API. Check the URL and port, that the "
            "management plugin is enabled, and that any port forward is still running."
        )
    return f"The Management API request failed ({type(exc).__name__}). Check the URL and port."


@dataclass(frozen=True)
class Binding:
    destination: str
    kind: str
    routing_key: str
    arguments: dict


def segment(value: str) -> str:
    return quote(value, safe="") if value not in {".", ".."} else "%2E" * len(value)


def incoming_delivery(item) -> Delivery:
    properties = {
        key: getattr(item, key)
        for key in (
            "message_id",
            "correlation_id",
            "content_type",
            "content_encoding",
            "delivery_mode",
            "timestamp",
            "redelivered",
            "headers",
            "type",
            "app_id",
            "reply_to",
            "priority",
            "expiration",
        )
    }
    return Delivery(
        capture_time(),
        item.exchange or "",
        item.routing_key or "",
        item.body,
        json.dumps(properties, default=str),
    )


class Broker:
    def __init__(self, management: str, amqp: str, user: str, password: str) -> None:
        self.management = management.rstrip("/")
        self.amqp = amqp
        self.auth = (user, password)
        parts = urlsplit(amqp)
        self.vhost = unquote(parts.path[1:]) or "/"
        host = parts.hostname or "localhost"
        if ":" in host:
            host = f"[{host}]"
        default_port = 5671 if parts.scheme == "amqps" else 5672
        self.identity = (
            f"{parts.scheme}://{host}:{parts.port or default_port}/{segment(self.vhost)}"
        )
        self.label = f"{host} / {self.vhost}"
        self.cluster_hint = parts.hostname or ""
        self.cluster_name = ""
        self.environment = "auto"
        self.delivery_stream = False
        self.read_only = False
        self.proto_config = ""
        self.docker_container = ""
        self.prometheus_url = ""
        self.prometheus_job = ""

    @property
    def production_risk(self) -> bool:
        names = (self.cluster_name.casefold(), self.cluster_hint.casefold())
        if self.environment == "production" or any("prod" in name for name in names):
            return True
        if self.environment == "non-production" or self.docker_container:
            return False
        known = {"dev", "development", "test", "qa", "uat", "staging", "stage", "sandbox"}
        return not any(known.intersection(re.split(r"[^a-z0-9]+", name)) for name in names)

    def require_write(self) -> None:
        if self.read_only:
            raise BrokerError("This connection profile is read-only.")

    async def request(self, method: str, path: str, **kwargs):
        if method.upper() != "GET":
            self.require_write()
        try:
            async with httpx.AsyncClient(auth=self.auth, timeout=8, trust_env=False) as client:
                response = await client.request(method, f"{self.management}/api/{path}", **kwargs)
                response.raise_for_status()
                return response.json() if response.content else None
        except httpx.HTTPStatusError as exc:
            raise BrokerError(status_failure(exc.response.status_code)) from None
        except (httpx.RequestError, ValueError) as exc:
            raise BrokerError(request_failure(exc)) from None

    async def resources(self, kind: str) -> list[dict]:
        return await self.management_list(f"{kind}/{segment(self.vhost)}")

    async def management_list(self, path: str, **params: str) -> list[dict]:
        items: list[dict] = []
        for page in range(1, 10_001):
            result = await self.request(
                "GET", path, params={**params, "page": page, "page_size": 100}
            )
            if isinstance(result, list):
                return result
            items.extend(result["items"])
            if page >= result["page_count"]:
                return items
        raise BrokerError("The management API returned too many pages.")

    async def purge_queue(self, name: str) -> None:
        self.require_write()
        path = f"queues/{segment(self.vhost)}/{segment(name)}"
        queue = await self.request("GET", path)
        if queue.get("type") not in {"classic", "quorum"}:
            raise BrokerError("Only classic and quorum queues can be purged.")
        await self.request("DELETE", f"{path}/contents")

    async def topology(self) -> list[Source]:
        exchanges, queues = await asyncio.gather(
            self.resources("exchanges"),
            self.resources("queues"),
        )
        return [
            *(Source("Exchange", item["name"], item["type"]) for item in exchanges),
            *(
                Source(
                    "Stream" if item["type"] == "stream" else "Queue",
                    item["name"],
                    item["type"],
                    ready=item.get("messages_ready"),
                    consumers=item.get("consumers"),
                )
                for item in queues
            ),
        ]

    async def bindings(self, source: Source) -> list[Binding]:
        vhost = segment(self.vhost)
        name = segment(source.name)
        if source.kind != "Exchange":
            path = f"queues/{vhost}/{name}/bindings"
        else:
            path = f"exchanges/{vhost}/{name or 'amq.default'}/bindings/source"
        items = await self.request("GET", path)
        return [
            Binding(
                item["source"],
                "source exchange",
                item["routing_key"],
                item["arguments"],
            )
            if source.kind != "Exchange"
            else Binding(
                item["destination"],
                item["destination_type"],
                item["routing_key"],
                item["arguments"],
            )
            for item in items
        ]

    async def create_queue(self, name: str, durable: bool) -> None:
        await self.request(
            "PUT",
            f"queues/{segment(self.vhost)}/{segment(name)}",
            json={
                "durable": durable,
                "auto_delete": False,
                "arguments": {},
            },
        )

    async def publish(self, exchange: str, key: str, body: bytes, properties: dict) -> None:
        async with self.publisher(exchange, key) as send:
            await send(body, properties)

    @asynccontextmanager
    async def publisher(self, exchange: str, key: str):
        self.require_write()
        try:
            async with await aio_pika.connect(self.amqp, timeout=8) as connection:
                channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
                target = (
                    await channel.get_exchange(exchange, ensure=False)
                    if exchange
                    else channel.default_exchange
                )

                async def send(body: bytes, properties: dict) -> None:
                    result = await target.publish(
                        aio_pika.Message(body, **properties),
                        key,
                        mandatory=True,
                        timeout=8,
                    )
                    if result is not True and not isinstance(result, spec.Basic.Ack):
                        raise BrokerError("RabbitMQ did not confirm the publish.")

                yield send
        except PublishError:
            raise BrokerError(
                "RabbitMQ returned the message. No queue accepted this route."
            ) from None
        except DeliveryError:
            raise BrokerError("RabbitMQ negatively acknowledged the publish.") from None
        except (
            AMQPError,
            ChannelInvalidStateError,
            OSError,
            ValueError,
            TypeError,
            OverflowError,
        ) as exc:
            raise BrokerError(
                f"Publish failed ({type(exc).__name__}). Check the destination, permissions and message fields."
            ) from None

    @asynccontextmanager
    async def queue_reader(self, source: Source) -> AsyncGenerator[aio_pika.abc.AbstractQueue]:
        self.require_write()
        if source.kind != "Queue":
            raise BrokerError("Choose a classic or quorum queue.")
        if self.delivery_stream and topology_dataset(source.name):
            raise BrokerError("Use an exchange tap or native stream for this ingestion queue.")
        async with await aio_pika.connect(self.amqp, timeout=8) as connection:
            channel = await connection.channel()
            yield await channel.get_queue(source.name)

    async def snapshot(
        self,
        source: Source,
        limit: int,
        *,
        max_body_bytes: int | None = None,
        capture: Callable[[aio_pika.abc.AbstractIncomingMessage], Delivery] = incoming_delivery,
    ) -> list[Delivery]:
        if source.kind != "Queue" or not 1 <= limit <= 100:
            raise BrokerError("Choose a classic or quorum queue and a limit from 1 to 100.")
        try:
            async with self.queue_reader(source) as queue:
                fetched = []
                size = 0
                for _ in range(limit):
                    item = await queue.get(fail=False, timeout=5)
                    if item is None:
                        break
                    if max_body_bytes is not None:
                        size += len(item.body)
                        if size > max_body_bytes:
                            raise BrokerError(
                                "Queue snapshot exceeds the configured body size limit."
                            )
                    fetched.append(item)
                deliveries = [capture(item) for item in fetched]
                if fetched:
                    await fetched[-1].nack(multiple=True, requeue=True)
                return deliveries
        except (AMQPError, ChannelInvalidStateError, OSError) as exc:
            raise BrokerError(
                f"Queue snapshot failed ({type(exc).__name__}). The broker releases unacknowledged deliveries."
            ) from None

    @asynccontextmanager
    async def stream(
        self, source: Source, *, ack_stream: bool = True, prefetch: int = 32
    ) -> AsyncGenerator[Callable[[Receive], Awaitable[None]]]:
        if source.kind != "Stream":
            self.require_write()
        if self.delivery_stream and source.kind == "Queue" and topology_dataset(source.name):
            raise BrokerError("Use an exchange tap or native stream for this ingestion queue.")
        bindings = await self.bindings(source) if source.kind == "Watch" else []
        watched = [binding for binding in bindings if binding.destination]
        if source.kind == "Watch" and not watched:
            raise BrokerError("This queue only receives traffic through the default exchange.")
        try:
            connection = await aio_pika.connect(self.amqp, timeout=8)
            async with connection:
                channel = await connection.channel()
                await channel.set_qos(prefetch_count=prefetch)
                if source.kind in {"Exchange", "Watch"}:
                    queue = await channel.declare_queue(exclusive=True, auto_delete=True)
                    if source.kind == "Exchange":
                        await queue.bind(source.name, routing_key=source.routing_key)
                    for binding in watched:
                        await queue.bind(
                            binding.destination,
                            routing_key=binding.routing_key,
                            arguments=binding.arguments,
                        )
                else:
                    queue = await channel.get_queue(source.name)
                args = {"x-stream-offset": source.offset} if source.kind == "Stream" else None
                async with queue.iterator(arguments=args) as deliveries:

                    async def consume(receive: Receive) -> None:
                        async for item in deliveries:
                            await receive(incoming_delivery(item))
                            if source.kind != "Stream" or ack_stream:
                                await item.ack()

                    yield consume
        except (AMQPError, OSError) as exc:
            raise BrokerError(
                f"AMQP stream ended ({type(exc).__name__}). Check the broker, source and permissions."
            ) from None

    @asynccontextmanager
    async def export_messages(
        self, source: Source, limit: int, idle: float, *, ack_stream: bool = True
    ):
        if source.kind != "Stream":
            self.require_write()
        async with await aio_pika.connect(self.amqp, timeout=8) as connection:
            channel = await connection.channel()
            queue = await channel.get_queue(source.name)
            if source.kind == "Stream":
                await channel.set_qos(prefetch_count=min(limit, 128))
                async with queue.iterator(
                    arguments={"x-stream-offset": source.offset}, timeout=idle
                ) as items:

                    async def stream_deliveries():
                        try:
                            for _ in range(limit):
                                item = await anext(items)
                                yield incoming_delivery(item)
                                if ack_stream:
                                    await item.ack()
                        except TimeoutError, StopAsyncIteration:
                            return

                    yield None, stream_deliveries()
            else:
                ready = queue.declaration_result.message_count or 0
                expected = min(ready, limit)

                async def queue_deliveries():
                    for _ in range(expected):
                        item = await queue.get(fail=False, timeout=idle)
                        if item is None:
                            return
                        # Closing this dedicated connection requeues every unacknowledged delivery.
                        yield incoming_delivery(item)

                yield expected, queue_deliveries()


class DemoBroker:
    production_risk = False
    delivery_stream = False
    read_only = False
    identity = "demo"
    label = "Local demo"
    vhost = "/"
    cluster_hint = ""
    cluster_name = ""

    def __init__(self) -> None:
        self.sources = [
            Source("Exchange", "commerce.events", "topic"),
            Source("Exchange", "shipping.events", "fanout"),
            Source("Exchange", "billing.commands", "direct"),
            Source("Queue", "fulfilment.orders", "classic", ready=12, consumers=0),
            Source("Queue", "ledger.invoices", "quorum", ready=14, consumers=1),
            Source("Stream", "commerce.audit", "stream"),
        ]

    async def topology(self) -> list[Source]:
        return self.sources.copy()

    async def publish(self, exchange: str, key: str, body: bytes, properties: dict) -> None:
        """Simulate a confirmed publish without a connection."""

    @asynccontextmanager
    async def publisher(self, exchange: str, key: str):
        async def send(body: bytes, properties: dict) -> None:
            await self.publish(exchange, key, body, properties)

        yield send

    async def bindings(self, source: Source) -> list[Binding]:
        if source.name == "commerce.events":
            return [
                Binding("fulfilment.orders", "queue", "order.*", {}),
                Binding("ledger.invoices", "queue", "invoice.*", {}),
            ]
        if source.name in {"fulfilment.orders", "ledger.invoices"}:
            key = "order.*" if source.name == "fulfilment.orders" else "invoice.*"
            return [Binding("commerce.events", "source exchange", key, {})]
        return []

    async def create_queue(self, name: str, durable: bool) -> None:
        source = Source("Queue", name, "classic")
        if source not in self.sources:
            self.sources.append(source)

    @asynccontextmanager
    async def stream(
        self, source: Source, *, ack_stream: bool = True, prefetch: int = 32
    ) -> AsyncGenerator[Callable[[Receive], Awaitable[None]]]:
        async def consume(receive: Receive) -> None:
            index = 0
            while True:
                routing = (
                    ("shipment.dispatched",)
                    if source.name == "shipping.events"
                    else (source.routing_key or "invoice.issue",)
                    if source.exchange_type == "direct"
                    else ("order.created", "order.paid", "invoice.issued", "order.shipped")
                )
                key = routing[index % len(routing)]
                index += 1
                if source.kind == "Exchange" and source.exchange_type == "topic":
                    if not topic_matches(source.routing_key.split("."), key.split(".")):
                        await asyncio.sleep(0.25)
                        continue
                elif (
                    source.name == "fulfilment.orders"
                    and not key.startswith("order.")
                    or source.name == "ledger.invoices"
                    and not key.startswith("invoice.")
                ):
                    continue
                exchange = source.name if source.kind == "Exchange" else "commerce.events"
                await receive(
                    Delivery(
                        capture_time(),
                        exchange,
                        key,
                        json.dumps(
                            {
                                "event": key,
                                "order_id": f"ORD-{2040 + index}",
                                "region": "ap-southeast-2",
                                "total": 129.50,
                                "currency": "AUD",
                            },
                            ensure_ascii=False,
                        ).encode(),
                        json.dumps(
                            {
                                "content_type": "application/json",
                                "headers": {"producer": "demo", "schema_version": 1},
                            }
                        ),
                    )
                )
                await asyncio.sleep(0.32)

        yield consume

    @asynccontextmanager
    async def export_messages(self, source: Source, limit: int, idle: float, *, ack_stream=True):
        count = min(limit, source.ready if source.ready is not None else 12)

        async def deliveries():
            for index in range(count):
                await asyncio.sleep(0.02)
                key = ("order.created", "order.paid")[index % 2]
                yield Delivery(
                    capture_time(),
                    "commerce.events",
                    key,
                    json.dumps({"order": index, "event": key}).encode(),
                    "{}",
                )

        yield count if source.kind == "Queue" else None, deliveries()


def topic_matches(pattern: list[str], words: list[str]) -> bool:
    positions = {0}
    for part in pattern:
        if not positions:
            return False
        if part == "#":
            positions = set(range(min(positions), len(words) + 1))
        else:
            positions = {
                index + 1
                for index in positions
                if index < len(words) and (part == "*" or part == words[index])
            }
    return len(words) in positions
