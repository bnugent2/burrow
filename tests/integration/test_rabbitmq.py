"""Broker integration runs against the same RabbitMQ image in Compose and GitLab."""

import asyncio
import os
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import aio_pika
import pytest

from burrow.broker import Broker, BrokerError

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session")
async def broker_url():
    url = os.getenv("BROKER_URL", "amqp://burrow-test:burrow-test@127.0.0.1:25672/")
    parts = urlsplit(url)
    port = parts.port or (5671 if parts.scheme == "amqps" else 5672)
    for _ in range(24):
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(parts.hostname, port), timeout=0.7
            )
        except (OSError, TimeoutError):
            await asyncio.sleep(0.5)
        else:
            writer.close()
            await writer.wait_closed()
            return url
    if os.getenv("CI"):
        pytest.fail("RabbitMQ integration service did not become reachable.")
    pytest.skip("RabbitMQ is unavailable. Run just services-up or set BROKER_URL.")


async def test_confirmed_publish_reaches_exclusive_queue(broker_url):
    parts = urlsplit(broker_url)
    host = parts.hostname or "127.0.0.1"
    management = os.getenv("BURROW_TEST_MANAGEMENT_URL", f"http://{host}:25673")
    broker = Broker(
        management, broker_url, unquote(parts.username or ""), unquote(parts.password or "")
    )
    async with await aio_pika.connect(broker_url, timeout=8) as connection:
        channel = await connection.channel()
        queue = await channel.declare_queue(f"burrow-test-{uuid4().hex}", exclusive=True)
        for _ in range(10):
            if any(source.name == queue.name for source in await broker.topology()):
                break
            await asyncio.sleep(0.25)
        else:
            pytest.fail("RabbitMQ Management did not list the exclusive queue.")

        await broker.publish(
            "", queue.name, b'{"Burrow":"test"}', {"headers": {"source": "integration"}}
        )
        message = await queue.get(timeout=5)
        assert message is not None
        assert message.body == b'{"Burrow":"test"}'
        assert message.headers["source"] == "integration"
        await message.ack()
        with pytest.raises(BrokerError, match="No queue accepted"):
            await broker.publish("", f"missing-{uuid4().hex}", b"test", {})


async def test_live_topology_models_management_bindings_and_consumers(broker_url):
    from burrow.live_topology.api import Reader, TopologyError

    parts = urlsplit(broker_url)
    management = os.getenv("BURROW_TEST_MANAGEMENT_URL", f"http://{parts.hostname}:25673")
    broker = Broker(
        management, broker_url, unquote(parts.username or ""), unquote(parts.password or "")
    )
    reader = Reader(broker.management, broker.auth)
    name = "burrow-map-" + uuid4().hex
    try:
        for _ in range(30):
            try:
                await reader.overview()
            except TopologyError:
                await asyncio.sleep(0.5)
            else:
                break
        else:
            pytest.fail("RabbitMQ Management API did not become ready.")
        async with await aio_pika.connect(broker_url, timeout=8) as connection:
            channel = await connection.channel()
            exchange = await channel.declare_exchange(name, "topic", auto_delete=True)
            queue = await channel.declare_queue(name, exclusive=True)
            await queue.bind(exchange, routing_key="delivery.#")

            async def consume(message):
                await message.ack()

            tag = await queue.consume(consume)
            source, target = (broker.vhost, "exchange", name), (broker.vhost, "queue", name)
            for _ in range(24):
                graph = await reader.structure(broker.vhost)
                links = [(edge.source, edge.target, edge.routing_key) for edge in graph.edges]
                if (source, target, "delivery.#") in links and any(
                    edge.source == target and edge.target[1] == "consumer" and tag in edge.target[2]
                    for edge in graph.edges
                ):
                    break
                await asyncio.sleep(0.25)
            else:
                pytest.fail(
                    "The management snapshot did not include the exchange, binding and consumer."
                )
            assert graph.nodes[source].subtype == "topic"
            queues, _ = await reader.rates(broker.vhost)
            assert any(row.get("name") == name for row in queues)
            await queue.cancel(tag)
    finally:
        await reader.close()
