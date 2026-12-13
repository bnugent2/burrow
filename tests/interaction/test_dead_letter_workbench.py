import asyncio
import json
from contextlib import asynccontextmanager

from textual.widgets import Button, Input, Label, Select, SelectionList, Static, Switch, TextArea

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.models import Delivery
from burrow.dead_letters.view import DeadLetterScreen
from burrow.publish.delivery_view import DeliveryPublishScreen, DeliveryReview
from burrow.publish.publishing import PublishScreen
from burrow.publish.templates_view import TemplateValues
from burrow.ui.widgets import Question


async def until(predicate):
    async with asyncio.timeout(8):
        while not predicate():
            await asyncio.sleep(0.025)


async def test_compact_dead_letter_copy_reviews_masked_sample_and_keeps_original(
    tmp_path, monkeypatch
):
    broker = DemoBroker()
    app = BurrowApp(broker, None, settings_path=tmp_path / "settings.json")
    app.settings.query_mask_rules = '[{"target":"json","path":"/Secret"}]'
    queue = "fulfilment.orders"
    sent = []
    original = Delivery(
        "",
        "dead",
        "order.created",
        b'{"Secret":"private-body"}',
        json.dumps(
            {
                "headers": {
                    "x-death": [
                        {
                            "reason": "expired",
                            "queue": "retry",
                            "exchange": "",
                            "routing-keys": [queue],
                        }
                    ]
                }
            }
        ),
    )

    async def read(_broker, name, count):
        assert name == queue
        return (original,)

    async def publish(exchange, key, body, props):
        sent.append((exchange, key, body))

    monkeypatch.setattr("burrow.dead_letters.view.sample", read)
    monkeypatch.setattr(broker, "publish", publish)
    async with app.run_test(size=(80, 24)) as pilot:
        app.switch_view("topology")
        await pilot.pause()
        assert await pilot.click("#topology-dead-letters")
        await until(lambda: isinstance(app.screen, DeadLetterScreen) and bool(app.screen.topology))
        screen = app.screen
        screen.query_one("#dead-letter-all", Switch).value = True
        await until(lambda: not screen.query_one("#dead-letter-mark", Button).disabled)
        screen.query_one("#dead-letter-queue", Select).value = queue
        screen.query_one("#dead-letter-mark", Button).press()
        await until(lambda: queue in screen.marked())
        assert screen.query_one("#dead-letter-mode", Select).value == "copy"
        screen.query_one("#dead-letter-sample", Button).press()
        await until(lambda: isinstance(app.screen, Question))
        await pilot.pause()
        assert "Requeue can change order" in app.screen.description
        assert not sent
        app.screen.query_one("#confirm", Button).press()
        await until(lambda: bool(screen.rows))
        await pilot.pause()
        listing = screen.query_one("#dead-letter-list", SelectionList)
        listing.focus()
        await pilot.pause()
        await pilot.press("space")
        await until(lambda: listing.selected == [1])
        await pilot.pause()
        detail = str(screen.query_one("#dead-letter-detail", Static).render())
        assert "private-body" not in detail
        assert "[redacted]" in detail
        screen.query_one("#dead-letter-review", Button).press()
        await until(lambda: isinstance(app.screen, DeliveryReview))
        await pilot.pause()
        assert "Originals remain" in app.screen.preview and queue in app.screen.preview
        app.screen.query_one("#delivery-confirm", Button).press()
        await until(
            lambda: "Copied" in str(screen.query_one("#dead-letter-results", Static).render())
        )
        assert screen.deliveries == (original,)
        assert sent == [("", queue, original.body)]


async def test_amqp_template_prompt_preview_is_the_payload_confirmed(tmp_path, monkeypatch):
    broker = DemoBroker()
    app = BurrowApp(broker, None, settings_path=tmp_path / "settings.json")
    sent = []

    async def publish(exchange, key, body, props):
        sent.append(body)

    monkeypatch.setattr(broker, "publish", publish)
    async with app.run_test(size=(80, 24)) as pilot:
        screen = PublishScreen(broker)
        await app.push_screen(screen)
        screen.query_one("#publish-template", Switch).value = True
        screen.query_one("#publish-body", TextArea).load_text(
            '{"Key":{{sequence}},"Id":{{uuid}},"Prompt":"{{prompt:name}}"}'
        )
        screen.query_one("#publish-review", Button).press()
        await until(lambda: isinstance(app.screen, TemplateValues))
        await pilot.pause()
        app.screen.query_one("#template-field-0", Input).value = 'codex "test"'
        app.screen.query_one("#template-preview", Button).press()
        await until(lambda: isinstance(app.screen, DeliveryReview))
        await pilot.pause()
        first = app.screen.preview.split("\n\n", maxsplit=1)[1].encode()
        assert json.loads(first)["Prompt"] == 'codex "test"'
        assert not sent
        app.screen.query_one("#delivery-confirm", Button).press()
        await until(lambda: bool(sent))
        assert sent == [first]


async def test_delivery_template_batch_rendering_uses_preview_then_fresh_values(
    tmp_path, monkeypatch
):
    broker = DemoBroker()
    app = BurrowApp(broker, None, settings_path=tmp_path / "settings.json")
    sent = []

    @asynccontextmanager
    async def publisher(exchange, key):
        async def send(body, props):
            sent.append(body)

        yield send

    monkeypatch.setattr(broker, "publisher", publisher)
    async with app.run_test(size=(80, 24)) as pilot:
        screen = DeliveryPublishScreen(broker, "", "lab.readings.v1")
        await app.push_screen(screen)
        await pilot.pause()
        screen.query_one("#delivery-template", Switch).value = True
        screen.query_one("#delivery-source", Input).value = "test"
        screen.query_one("#delivery-count", Input).value = "3"
        screen.query_one("#delivery-rate", Input).value = "100"
        screen.query_one("#delivery-batch", Input).value = "1"
        screen.query_one("#delivery-body", TextArea).load_text(
            '[{"Value":{{sequence}},"Id":{{uuid}}},{"Value":"{{sequence}}","Id":{{uuid}}}]'
        )
        screen.query_one("#delivery-review", Button).press()
        await until(lambda: isinstance(app.screen, DeliveryReview))
        await pilot.pause()
        first = app.screen.preview.split("\n\n")[-1].encode()
        assert not sent
        app.screen.query_one("#delivery-confirm", Button).press()
        await until(lambda: "Finished" in str(screen.query_one("#delivery-status", Label).render()))
        assert sent[0] == first
        rows = [json.loads(body)[0] for body in sent]
        assert [row["Value"] for row in rows] == [1, "2", 3]
        assert len({row["Id"] for row in rows}) == 3
