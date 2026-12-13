import asyncio
from contextlib import asynccontextmanager

import pytest
from textual.widgets import Button, Input, Label, Select

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings
from burrow.core.models import Delivery, Source, source_scope
from burrow.notifications import NotificationEvent, Notifier
from burrow.notifications.environment import detect
from burrow.notifications.settings import NotificationSettings
from burrow.watches.core import WatchMonitor, WatchRule

pytestmark = pytest.mark.e2e


class FeedBroker(DemoBroker):
    def __init__(self):
        super().__init__()
        self.feed = asyncio.Queue()

    @asynccontextmanager
    async def stream(self, source):
        async def consume(receive):
            while True:
                await receive(await self.feed.get())

        yield consume


class CaptureToast:
    name = "toast"

    def __init__(self):
        self.events = []

    def available(self, env):
        return True

    async def send(self, notification, settings):
        self.events.append(notification)
        return True


async def eventually(pilot, predicate):
    async with asyncio.timeout(10):
        while not predicate():
            await pilot.pause(0.05)


async def enter(pilot, selector):
    button = pilot.app.screen.query_one(selector, Button)
    assert not button.disabled
    button.focus()
    await pilot.press("enter")
    await pilot.pause()


async def test_edit_queue_watch_notify_through_notifier_and_remove_rule(tmp_path):
    path = tmp_path / "settings.json"
    broker = FeedBroker()
    source = Source("Queue", "fulfilment.orders", "classic")
    scope = source_scope(broker.identity, source)
    toast = CaptureToast()
    notifier = Notifier([toast], lambda: detect({}, platform="linux", tty=False))
    now = 0
    settings = Settings(notifications=NotificationSettings(debounce_ms=0))
    app = BurrowApp(broker, None, settings=settings, settings_path=path, notifier=notifier)
    app.watch_monitor = WatchMonitor(lambda: now)
    delivery = Delivery(
        "", "commerce.events", "order.created", b'{"state":"ready","token":"private-value"}', "{}"
    )
    async with app.run_test(size=(80, 24)) as pilot:
        app.stream.open_source(source)
        await eventually(pilot, lambda: app.stream.state == "Live")
        await enter(pilot, "#stream-watch-rules")
        assert any("Queue reads" in str(label.render()) for label in app.screen.query(Label))
        app.screen.query_one("#watch-rule-name", Input).value = "Order ready"
        app.screen.query_one(
            "#watch-rule-condition", Input
        ).value = "routing_key=order.* json.state=ready"
        await enter(pilot, "#watch-rule-save")
        await eventually(pilot, lambda: scope in app.settings.watch_rules)
        assert Settings.load(path).watch_rules[scope] == (
            WatchRule("Order ready", "routing_key=order.* json.state=ready"),
        )

        broker.feed.put_nowait(delivery)
        broker.feed.put_nowait(delivery)
        await eventually(pilot, lambda: len(app.stream.entries) == 2 and len(toast.events) == 1)
        assert toast.events[0].event is NotificationEvent.ATTENTION
        assert "private-value" not in toast.events[0].message

        now = 30
        await enter(pilot, "#pause")
        broker.feed.put_nowait(delivery)
        await eventually(pilot, lambda: len(toast.events) == 2)
        await enter(pilot, "#stream-watch-rules")
        app.screen.query_one("#watch-rule-select", Select).value = 0
        await pilot.pause()
        await enter(pilot, "#watch-rule-remove")
        await eventually(pilot, lambda: scope not in app.settings.watch_rules)
        now = 60
        broker.feed.put_nowait(delivery)
        await eventually(pilot, lambda: len(app.stream.entries) == 4)
        assert len(toast.events) == 2


async def test_configure_watch_and_follow_in_query(tmp_path):
    broker = FeedBroker()
    path = tmp_path / "settings.json"
    toast = CaptureToast()
    app = BurrowApp(
        broker,
        None,
        settings_path=path,
        settings=Settings(notifications=NotificationSettings(debounce_ms=0)),
        notifier=Notifier([toast], lambda: detect({}, platform="linux", tty=False)),
    )
    async with app.run_test(size=(100, 30)) as pilot:
        app.switch_view("query")
        await eventually(pilot, lambda: "Stream:commerce.audit" in app.query_view.sources)
        app.query_view.query_one("#query-source", Select).value = "Stream:commerce.audit"
        await pilot.pause()
        await enter(pilot, "#query-watch-rules")
        app.screen.query_one("#watch-rule-name", Input).value = "Audit marker"
        app.screen.query_one("#watch-rule-condition", Input).value = "header.team=ops"
        await enter(pilot, "#watch-rule-save")
        await eventually(pilot, lambda: bool(app.settings.watch_rules))

        await enter(pilot, "#query-follow")
        await enter(pilot, "#confirm")
        broker.feed.put_nowait(Delivery("", "events", "audit", b"{}", '{"headers":{"team":"ops"}}'))
        await eventually(pilot, lambda: len(toast.events) == 1)
        await enter(pilot, "#query-follow")
        assert app.query_view.stream_worker is None
