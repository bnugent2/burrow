import asyncio
import gzip
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from zipfile import ZipFile

import pytest
from textual.widgets import Input, Label, Select

from burrow.app import BurrowApp
from burrow.broker.client import Broker, DemoBroker
from burrow.core.exports import ExportControl, Plan, Target, parse_file_size, run_exports
from burrow.core.models import Delivery, capture_time
from burrow.publish.delivery import FORMATS, DeliveryPublish, example_payload, outgoing_properties
from burrow.publish.delivery_stream import SCHEMA_TYPES, identify, parse_batch
from burrow.publish.delivery_view import DeliveryPublishScreen, DeliveryReview
from burrow.publish.publishing import PublishScreen


@pytest.mark.parametrize("kind", [kind for _, kind in FORMATS])
def test_publish_formats_round_trip(kind):
    audit = kind == "audit-log"
    spec = DeliveryPublish(
        "x.deliverystream.auditlog" if audit else "x.deliverystream.lab.readings.v1",
        "access-control.UserChange.v1" if audit else "lab.readings.v1",
        "burrow.lab",
        "test",
        "test",
        kind,
        "update" if audit else "create",
        compress=True,
        low_latency=kind.startswith("hds"),
        legacy_header=kind == "hds-lsj",
    )
    payload = example_payload(kind)
    groups = spec.batches(payload, 1)
    for body, props in groups:
        assert gzip.decompress(body)
        headers = props["headers"]
        assert headers.get("headerVersion", headers.get("version")) == 1
        delivery = Delivery("", spec.exchange, spec.routing_key, body, json.dumps(props))
        envelope = identify(delivery)
        assert envelope is not None and not envelope.warnings
        batch = parse_batch(delivery, envelope)
        assert not batch.warnings
        if kind in SCHEMA_TYPES:
            assert batch.templates
        else:
            assert len(batch.records) == 1
        if audit:
            assert "recordCount" not in headers and "lowLatency" not in headers
            assert (
                outgoing_properties(props)["message_id"] != outgoing_properties(props)["message_id"]
            )
        if kind in {"native", "hds-lsj", "hds-json"}:
            assert headers["recordCount"] == 1


def test_preserves_json_shape_and_rejects_invalid_inputs():
    spec = DeliveryPublish("", "lab.readings.v1", "burrow.lab", "test", "test", "data-log")
    payload = '{"Records":[{"Reading":10},{"Reading":20}]}'
    [(body, _)] = spec.batches(payload, 0)
    assert body.decode() == payload
    with pytest.raises(ValueError, match="PascalCase"):
        spec.batches('{"lowercase":true}', 0)
    with pytest.raises(ValueError, match="namespace.dataset"):
        replace(spec, routing_key="bad-key").batches(payload, 0)


@pytest.mark.parametrize("compression", ["plain", "gzip", "zip"])
async def test_export_rotates_at_json_byte_limit_and_keeps_oversized_message(tmp_path, compression):
    class Payloads(DemoBroker):
        @asynccontextmanager
        async def export_messages(self, source, limit, idle):
            async def deliveries():
                for route, size in (
                    ("orders", 200),
                    ("audit", 200),
                    ("orders", 200),
                    ("orders", 1500),
                    ("orders", 200),
                ):
                    yield Delivery(capture_time(), "", route, b"x" * size, "{}")

            yield 5, deliveries()

    limit = parse_file_size("700 B")
    plan = Plan(
        (Target("fulfilment.orders", "Queue", 5),),
        str(tmp_path),
        compression=compression,
        split=True,
        max_file_bytes=limit,
    )
    saved = tmp_path / "plan.json"
    plan.save(saved)
    assert Plan.load(saved) == plan
    directory, (result,) = await run_exports(Payloads(), plan, ExportControl.create())
    assert result.count == 5
    assert result.oversized_parts == 1
    if compression == "zip":
        with ZipFile(directory / "capture.zip") as archive:
            parts = [(name, archive.read(name)) for name in archive.namelist()]
    else:
        parts = [
            (
                file.name,
                gzip.decompress(file.read_bytes()) if compression == "gzip" else file.read_bytes(),
            )
            for file in directory.iterdir()
        ]
    orders, all_indexes = [], []
    for name, raw in parts:
        data = json.loads(raw)
        assert ".part-" in name and data["summary"]["complete"]
        assert data["summary"]["oversized"] == (len(raw) > limit)
        if len(raw) > limit:
            assert len(data["messages"]) == 1
        indexes = [message["index"] for message in data["messages"]]
        all_indexes.extend(indexes)
        if data["meta"]["routing_key"] == "orders":
            orders.append((data["meta"]["part"], indexes))
    assert sorted(all_indexes) == [1, 2, 3, 4, 5]
    assert [i for _, indexes in sorted(orders) for i in indexes] == [1, 3, 4, 5]


async def test_production_publish_preview_and_stop(monkeypatch):
    broker = Broker("http://localhost", "amqp://localhost", "test", "test")
    broker.cluster_hint = "rmq-prod"
    sent = []
    started = asyncio.Event()

    @asynccontextmanager
    async def publisher(exchange, key):
        assert (exchange, key) == ("x.deliverystream.lab.readings.v1", "lab.readings.v1")

        async def send(body, properties):
            sent.append((body, properties))
            started.set()

        yield send

    monkeypatch.setattr(broker, "publisher", publisher)
    app = BurrowApp(broker, None)
    async with app.run_test(size=(80, 24)) as pilot:
        app.push_screen(
            PublishScreen(broker, "x.deliverystream.lab.readings.v1", "lab.readings.v1")
        )
        await pilot.pause()
        await pilot.click("#publish-delivery")
        assert isinstance(app.screen, DeliveryPublishScreen)
        screen = app.screen
        assert screen.query_one("#delivery-format", Select).value == "data-log"
        screen.query_one("#delivery-rate", Input).value = "0.05"
        screen.query_one("#delivery-count", Input).value = "3"
        await pilot.click("#delivery-review")
        await pilot.pause()
        assert isinstance(app.screen, DeliveryReview)
        assert "production" in app.screen.title_text
        assert not sent
        await pilot.click("#delivery-confirm")
        await asyncio.wait_for(started.wait(), 3)
        await pilot.click("#delivery-stop")
        await pilot.pause()
        assert len(sent) == 1
        assert "Stopped" in str(screen.query_one("#delivery-status", Label).render())
