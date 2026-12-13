import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from burrow.broker.client import BrokerError, DemoBroker
from burrow.cli.expect import expect_main
from burrow.core.expect import MAX_DELIVERIES, Assertion, AssertionResult, run_assertion
from burrow.core.masking import MaskRule
from burrow.core.models import Delivery, Source
from burrow.query.engine import QueryMessage, project
from burrow.watches.core import Condition, WatchMonitor, WatchRule

MESSAGE = Delivery(
    "",
    "commerce.events",
    "order.created",
    b'{"items":[{"state":"Ready Now"}],"secret":"private-body"}',
    json.dumps({"headers": {"team": "ops", "x-burrow-mask": ["/secret"]}, "app_id": "orders"}),
)


class FixtureReader(DemoBroker):
    def __init__(self, feed=(), *, unavailable=False):
        super().__init__()
        self.feed = feed
        self.unavailable = unavailable
        self.active = False
        self.released = False

    @asynccontextmanager
    async def stream(self, source, *, ack_stream=True, prefetch=32):
        if self.unavailable:
            raise BrokerError("unavailable")
        if source.kind == "Stream":
            assert not ack_stream and prefetch == MAX_DELIVERIES
        self.active = True

        async def consume(receive):
            for message in self.feed:
                await receive(message)
            await asyncio.Event().wait()

        try:
            yield consume
        finally:
            self.active = False
            self.released = True


def test_condition_uses_topic_and_shared_masked_fields():
    condition = Condition.parse(
        'routing_key=order.* header.team=OPS property.app_id=Orders json.items.0.state="Ready Now"'
    )
    message = QueryMessage(1, Source("Stream", "commerce.audit"), "/", MESSAGE)
    assert condition.matches(project(message))
    assert not condition.matches(project(message, (MaskRule("header", "TEAM"),)))
    assert not condition.matches(project(message, (MaskRule("column", "routing_key"),)))
    assert not Condition.parse("json.secret=private-body").matches(project(message))
    assert not Condition.parse("routing_key=order.*").matches(
        project(
            replace(
                message,
                delivery=replace(MESSAGE, routing_key="order.updates.created"),
            )
        )
    )


@pytest.mark.parametrize("expression", ('header.team="open', "secret=payload", " ", "json.=1"))
def test_invalid_condition(expression):
    with pytest.raises(ValueError):
        Condition.parse(expression)


async def test_watch_cooldown_is_shared_between_rules_and_masks_before_evaluating():
    now = 0
    watcher = WatchMonitor(lambda: now)
    message = QueryMessage(1, Source("Stream", "commerce.audit"), "/", MESSAGE)
    assert not await watcher.observe(
        message, (WatchRule("Sensitive", "json.secret=private-body"),), (), 30
    )
    first = (WatchRule("Ready", 'json.items.0.state="ready now"'),)
    second = (WatchRule("Orders", "routing_key=order.*"),)
    assert await watcher.observe(message, first, (), 30)
    now = 29
    assert not await watcher.observe(message, second, (), 30)
    now = 30
    assert await watcher.observe(message, second, (), 30)


async def test_assertion_counts_deliveries_and_signals_ready_before_consuming():
    other = replace(MESSAGE, routing_key="invoice.created")
    broker = FixtureReader((other, MESSAGE, MESSAGE))
    request = Assertion("Stream", "commerce.audit", Condition.parse("routing_key=order.*"), count=2)
    signals = []

    async def ready():
        signals.append(broker.active)

    assert await run_assertion(broker, request, ready=ready) == AssertionResult(
        "pass", "matched", 2, 3
    )
    assert signals == [True] and broker.released


async def test_timeout_releases_reader_and_open_error_never_signals_ready():
    request = Assertion(
        "Stream", "commerce.audit", Condition.parse("routing_key=order.*"), timeout=0.02
    )
    idle = FixtureReader()
    assert await run_assertion(idle, request) == AssertionResult("fail", "timeout")
    assert idle.released
    ready = AsyncMock()
    unavailable = FixtureReader(unavailable=True)
    assert await run_assertion(unavailable, request, ready=ready) == AssertionResult(
        "error", "broker_unavailable"
    )
    ready.assert_not_awaited()


async def test_exchange_requires_confirmation_and_nonproduction_writable_broker():
    request = Assertion("Exchange", "commerce.events", Condition.parse("routing_key=order.*"))
    broker = FixtureReader()
    with pytest.raises(ValueError, match="Confirm the tap"):
        await run_assertion(broker, request)
    request = replace(request, confirm_tap=True)
    broker.production_risk = True
    with pytest.raises(ValueError, match="non-production"):
        await run_assertion(broker, request)
    broker.production_risk = False
    broker.read_only = True
    with pytest.raises(ValueError, match="writable"):
        await run_assertion(broker, request)
    assert not broker.active and not broker.released


def test_assertion_cli_exit_codes_json_and_ready_signal(capsys):
    args = ["--demo", "--stream", "commerce.audit", "--ready", "--json"]
    assert expect_main([*args, "--where", "routing_key=order.*"]) == 0
    success = capsys.readouterr()
    assert success.err == "READY\n"
    assert json.loads(success.out) == {
        "outcome": "pass",
        "reason": "matched",
        "matched": 1,
        "received": 1,
    }
    assert expect_main([*args, "--where", "routing_key=missing", "--timeout", "0.03"]) == 1
    timeout = capsys.readouterr()
    assert json.loads(timeout.out)["reason"] == "timeout"
    assert expect_main([*args, "--where", "invalid=secret-value"]) == 2
    error = capsys.readouterr()
    assert json.loads(error.out)["outcome"] == "error"
    assert "READY" not in error.err and "secret-value" not in error.out + error.err
