"""Broker integration runs against the same RabbitMQ image in Compose and GitLab."""

import asyncio
import os
from contextlib import AsyncExitStack
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import aio_pika
import pytest
import pytest_asyncio

from burrow.broker.client import Broker, BrokerError

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def broker_url():
    url = os.getenv("BROKER_URL", "amqp://burrow-test:burrow-test@127.0.0.1:25672/")
    parts = urlsplit(url)
    port = parts.port or (5671 if parts.scheme == "amqps" else 5672)
    for _ in range(24):
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(parts.hostname, port), timeout=0.7
            )
        except OSError, TimeoutError:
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


async def test_route_dry_run_matches_broker_destinations(broker_url):
    from burrow.routing.core import dry_run, load_snapshot

    parts = urlsplit(broker_url)
    management = os.getenv("BURROW_TEST_MANAGEMENT_URL", f"http://{parts.hostname}:25673")
    broker = Broker(
        management, broker_url, unquote(parts.username or ""), unquote(parts.password or "")
    )
    prefix = "burrow-routing-" + uuid4().hex
    async with (
        await aio_pika.connect(broker_url, timeout=8) as connection,
        AsyncExitStack() as topology,
    ):
        channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
        fanout = await channel.declare_exchange(prefix + "-fanout", "fanout", auto_delete=True)
        topology.push_async_callback(fanout.delete, if_unused=False)
        headers = await channel.declare_exchange(prefix + "-headers", "headers", auto_delete=True)
        topology.push_async_callback(headers.delete, if_unused=False)
        topic = await channel.declare_exchange(prefix + "-topic", "topic", auto_delete=True)
        topology.push_async_callback(topic.delete, if_unused=False)
        direct = await channel.declare_exchange(
            prefix + "-direct",
            "direct",
            auto_delete=True,
            arguments={"alternate-exchange": fanout.name},
        )
        topology.push_async_callback(direct.delete, if_unused=False)
        queues = {
            label: await channel.declare_queue(prefix + "-" + label, exclusive=True)
            for label in ("main", "audit", "header", "parked")
        }
        await topic.bind(direct, routing_key="order.created")
        await direct.bind(topic, routing_key="order.#")
        await queues["main"].bind(direct, routing_key="order.created")
        await queues["main"].bind(topic, routing_key="order.*")
        await queues["audit"].bind(topic, routing_key="order.#")
        await queues["header"].bind(headers, arguments={"x-match": "all", "department": "ops"})
        await queues["parked"].bind(fanout)

        expected_exchanges = {direct.name, topic.name, headers.name, fanout.name}
        async with asyncio.timeout(10):
            while True:
                snapshot = await load_snapshot(broker)
                named = {item["name"] for item in snapshot["exchanges"]}
                if (
                    expected_exchanges <= named
                    and sum(row["source"] in expected_exchanges for row in snapshot["bindings"])
                    >= 7
                ):
                    break
                await asyncio.sleep(0.2)

        cases = (
            (direct, "order.created", {}, {"main", "audit"}),
            (topic, "order.other", {}, {"main", "audit", "parked"}),
            (headers, "", {"department": "ops"}, {"header"}),
            (fanout, "", {}, {"parked"}),
            (direct, "unmatched", {}, {"parked"}),
            (channel.default_exchange, queues["main"].name, {}, {"main"}),
        )
        for exchange, key, message_headers, expected in cases:
            report = dry_run(snapshot, exchange.name, key, message_headers)
            await exchange.publish(aio_pika.Message(b"stage-3", headers=message_headers), key)
            actual = set()
            for queue in queues.values():
                received = await queue.get(timeout=5, fail=False)
                if received is not None:
                    actual.add(queue.name)
                    await received.ack()
            assert actual == set(report.destinations) == {queues[name].name for name in expected}


async def test_expect_exchange_is_ready_before_publish_and_cleans_tap(broker_url):
    from burrow.core.expect import Assertion, AssertionResult, run_assertion
    from burrow.watches.core import Condition

    parts = urlsplit(broker_url)
    management = os.getenv("BURROW_TEST_MANAGEMENT_URL", f"http://{parts.hostname}:25673")
    broker = Broker(
        management, broker_url, unquote(parts.username or ""), unquote(parts.password or "")
    )
    broker.environment = "non-production"
    name = "burrow-expect-" + uuid4().hex
    async with (
        await aio_pika.connect(broker_url, timeout=8) as connection,
        AsyncExitStack() as resources,
    ):
        channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
        exchange = await channel.declare_exchange(name, "topic")
        resources.push_async_callback(exchange.delete, if_unused=False)
        endpoint = f"exchanges/%2F/{name}/bindings/source"
        for deliver in (True, False):
            ready = asyncio.Event()

            async def signal(event=ready):
                event.set()

            request = Assertion(
                "Exchange",
                name,
                Condition.parse("json.status=ready"),
                timeout=5 if deliver else 0.15,
                binding="order.*",
                confirm_tap=True,
            )
            async with asyncio.TaskGroup() as group:
                task = group.create_task(run_assertion(broker, request, ready=signal))
                await asyncio.wait_for(ready.wait(), 8)
                if deliver:
                    bindings = await broker.request("GET", endpoint)
                    assert len(bindings) == 1
                    await exchange.publish(aio_pika.Message(b'{"status":"ready"}'), "order.created")
            assert task.result() == (
                AssertionResult("pass", "matched", 1, 1)
                if deliver
                else AssertionResult("fail", "timeout")
            )
            async with asyncio.timeout(5):
                while await broker.request("GET", endpoint):
                    await asyncio.sleep(0.05)


async def test_expect_reads_native_stream_without_disturbing_another_consumer(broker_url):
    from burrow.core.expect import Assertion, AssertionResult, run_assertion
    from burrow.watches.core import Condition

    parts = urlsplit(broker_url)
    management = os.getenv("BURROW_TEST_MANAGEMENT_URL", f"http://{parts.hostname}:25673")
    broker = Broker(
        management, broker_url, unquote(parts.username or ""), unquote(parts.password or "")
    )
    broker.read_only = True
    name = "burrow-expect-stream-" + uuid4().hex
    async with (
        await aio_pika.connect(broker_url, timeout=8) as connection,
        AsyncExitStack() as resources,
    ):
        channel = await connection.channel(publisher_confirms=True, on_return_raises=True)
        queue = await channel.declare_queue(
            name, durable=True, arguments={"x-queue-type": "stream"}
        )
        resources.push_async_callback(queue.delete, if_unused=False, if_empty=False)
        await channel.set_qos(prefetch_count=4)
        ready = asyncio.Event()

        async def signal():
            ready.set()

        request = Assertion("Stream", name, Condition.parse("json.status=ready"), timeout=8)
        async with queue.iterator(arguments={"x-stream-offset": "first"}) as observer:
            async with asyncio.TaskGroup() as group:
                task = group.create_task(run_assertion(broker, request, ready=signal))
                await asyncio.wait_for(ready.wait(), 8)
                await channel.default_exchange.publish(
                    aio_pika.Message(b'{"status":"ready"}'), name
                )
            assert task.result() == AssertionResult("pass", "matched", 1, 1)
            message = await asyncio.wait_for(anext(observer), 5)
            assert message.body == b'{"status":"ready"}'
            await message.ack()


@pytest_asyncio.fixture
async def dead_letter_queues(broker_url):
    parts = urlsplit(broker_url)
    management = os.getenv("BURROW_TEST_MANAGEMENT_URL", f"http://{parts.hostname}:25673")
    broker = Broker(
        management, broker_url, unquote(parts.username or ""), unquote(parts.password or "")
    )
    broker.environment = "non-production"
    prefix = "burrow-dead-" + uuid4().hex
    async with (
        await aio_pika.connect(broker_url, timeout=8) as connection,
        AsyncExitStack() as stack,
    ):
        channel = await connection.channel()
        dead = await channel.declare_queue(prefix + "-dlq", durable=True)
        stack.push_async_callback(dead.delete, if_empty=False, if_unused=False)
        source = await channel.declare_queue(
            prefix,
            durable=True,
            arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": dead.name},
        )
        stack.push_async_callback(source.delete, if_empty=False, if_unused=False)
        destination = await channel.declare_queue(prefix + "-destination", durable=True)
        stack.push_async_callback(destination.delete, if_empty=False, if_unused=False)
        for body in (b"selected", b"untouched"):
            await broker.publish("", source.name, body, {"delivery_mode": 2})
            message = await source.get(timeout=5)
            assert message is not None
            await message.reject(requeue=False)
        for _ in range(30):
            if (await dead.declare()).message_count == 2:
                break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("The source did not dead-letter both messages.")
        yield broker, source, dead, destination


async def test_dead_letter_copy_and_move_preserve_unselected_deliveries(dead_letter_queues):
    from burrow.dead_letters.core import discover, latest_death, replay, replay_items, sample
    from burrow.routing.core import load_snapshot

    broker, source, dead, destination = dead_letter_queues
    topology = await load_snapshot(broker)
    assert discover(topology)[dead.name] == (source.name,)
    captured = await sample(broker, dead.name, 10)
    assert len(captured) == 2
    deaths = [latest_death(delivery.metadata["headers"]) for delivery in captured]
    assert deaths[0].reason == "rejected"
    assert deaths[0].route == ("", source.name)
    items = replay_items(captured, deaths, [1], None)
    result = await replay(broker, dead.name, items)
    assert result[0].status.startswith("Copied")
    copied = await source.get(timeout=5)
    assert copied is not None and copied.body == b"selected"
    assert "x-death" not in copied.headers
    await copied.ack()

    items = replay_items(captured, deaths, [1], ("", destination.name))
    result = await replay(broker, dead.name, items, move=True)
    assert result[0].status.startswith("Moved")
    moved = await destination.get(timeout=5)
    assert moved is not None and moved.body == b"selected"
    await moved.ack()
    remaining = await sample(broker, dead.name, 10)
    assert [message.body for message in remaining] == [b"untouched"]


async def test_dead_letter_move_retains_mandatory_return(dead_letter_queues):
    from burrow.dead_letters.core import replay, replay_items, sample

    broker, _, dead, _ = dead_letter_queues
    captured = await sample(broker, dead.name, 10)
    items = replay_items(captured, (), [1], ("", "missing-" + uuid4().hex))
    result = await replay(broker, dead.name, items, move=True)
    assert result[0].status == "Unconfirmed · original retained"
    assert {item.body for item in await sample(broker, dead.name, 10)} == {
        b"selected",
        b"untouched",
    }


async def test_interrupted_dead_letter_move_retains_original_and_confirmed_copy(
    dead_letter_queues, monkeypatch
):
    from burrow.dead_letters.core import replay, replay_items, sample

    broker, _, dead, destination = dead_letter_queues
    captured = await sample(broker, dead.name, 10)
    items = replay_items(captured, (), [1], ("", destination.name))
    real_publish = broker.publish
    confirmed = asyncio.Event()

    async def interrupt_after_confirmation(exchange, routing_key, body, props):
        await real_publish(exchange, routing_key, body, props)
        confirmed.set()
        await asyncio.Future()

    monkeypatch.setattr(broker, "publish", interrupt_after_confirmation)
    task = asyncio.create_task(replay(broker, dead.name, items, move=True))
    try:
        await asyncio.wait_for(confirmed.wait(), timeout=10)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    copy = await destination.get(timeout=5)
    assert copy is not None and copy.body == b"selected"
    await copy.ack()
    assert {message.body for message in await sample(broker, dead.name, 10)} == {
        b"selected",
        b"untouched",
    }
