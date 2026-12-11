"""Generate synthetic routes and bursts on the local integration broker."""

import asyncio
import contextlib
import json
import math
from uuid import uuid4

import aio_pika


async def run() -> None:
    # Use the Compose loopback listener exclusively. Never inherit a profile
    # or credentials from the working shell for generated traffic.
    broker = "amqp://burrow-test:burrow-test@127.0.0.1:25672/"
    async with await aio_pika.connect(broker, timeout=5) as connection:
        channel = await connection.channel()
        run_id = uuid4().hex[:6]
        exchange = await channel.declare_exchange(
            f"burrow-demo.{run_id}", "topic", auto_delete=True
        )
        queues = [
            await channel.declare_queue(f"burrow-demo.{run_id}.{name}", exclusive=True)
            for name in ("archive", "replay", "audit")
        ]
        for queue in queues:
            await queue.bind(exchange, routing_key="delivery.*")

        async def receive(message):
            await asyncio.sleep(0.25)
            await message.ack()

        for queue in queues[1:]:
            await queue.consume(receive)
        print(f"Synthetic traffic on {exchange.name}. Ctrl+C stops and removes the demo routes.")
        tick = 0
        while True:
            count = 2 + int(20 * (1 + math.sin(tick / 8)))
            for sequence in range(count):
                await exchange.publish(
                    aio_pika.Message(
                        json.dumps({"simulation": True, "sample": tick, "index": sequence}).encode()
                    ),
                    routing_key="delivery.updated",
                )
            tick += 1
            await asyncio.sleep(1)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run())
