import asyncio
import gzip
import json

import pytest
from hypothesis import given
from hypothesis import strategies as st
from textual.widgets import Button, Input, Label

from burrow.app import BurrowApp
from burrow.broker.client import Broker
from burrow.core.config import Profile
from burrow.core.history import WINDOW, History
from burrow.core.models import Delivery, Source, capture_time
from burrow.publish.delivery_stream import (
    export_records,
    match_fields,
    parse_filter,
    topology_dataset,
)
from burrow.screens.stream import Entry
from burrow.ui.widgets import DeliveryContext, DeliveryExport, Inspector, TapForm


def message(body, *, kind="data-log", mime="application/json", route_version="v1", **headers):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    return Delivery(
        capture_time(),
        "x.deliverystream.coreits",
        f"coreits.sign.{route_version}",
        data,
        json.dumps(
            {
                "app_id": "sign.coreits",
                "type": kind,
                "content_type": mime,
                "content_encoding": "gzip" if data.startswith(b"\x1f\x8b") else None,
                "correlation_id": "txn-1" if kind == "audit-log" else None,
                "headers": {"source": "cluster-prod", "environment": "prod", **headers},
            }
        ),
    )


@pytest.mark.parametrize(
    "kind,body,mime,header,expected",
    [
        (
            "data-log",
            [{"Text": "Open"}, {"Text": "Closed"}],
            "application/json",
            {"headerVersion": 1},
            2,
        ),
        ("", {"Records": [{"Text": "Open"}]}, "application/json", {"headerVersion": 1}, 1),
        (
            "hds-data",
            gzip.compress(b'{"DocumentId":"1","Timestamp":"2026-12-10","Data":{}}\n', mtime=0),
            "application/lsj",
            {"version": 1, "recordCount": 1, "lowLatency": 1},
            1,
        ),
        (
            "hds-data",
            {"DocumentId": "1", "Timestamp": "2026-12-10", "Data": {}},
            "application/json",
            {"headerVersion": 1, "recordCount": 1},
            1,
        ),
        (
            "audit-log",
            {"User": "user-1"},
            "application/json",
            {"headerVersion": 1, "eventType": "update"},
            1,
        ),
    ],
)
def test_supported_record_formats(kind, body, mime, header, expected):
    delivery = message(body, kind=kind, mime=mime, **header)
    assert delivery.envelope and not delivery.envelope.warnings
    assert delivery.batch and not delivery.batch.warnings
    assert len(delivery.batch.records) == expected


@given(st.lists(st.text(max_size=40), min_size=1, max_size=10))
def test_data_log_batch_preserves_record_order(texts):
    records = [{"Text": text} for text in texts]
    delivery = message(records, headerVersion=1)
    assert delivery.batch is not None
    assert list(delivery.batch.records) == records


def test_bad_lines_report_warnings_and_still_export_valid_records(tmp_path):
    delivery = message(
        b'{"DocumentId":"1","Timestamp":"x","Data":{}}\nnot json\n',
        kind="hds-data",
        mime="application/lsj",
        recordCount=2,
        headerVersion=2,
    )
    assert "Unsupported header version 2." in delivery.envelope.warnings
    assert delivery.batch.warnings == (
        "Line 2 is not valid JSON.",
        "recordCount declares 2, parsed 1.",
    )
    path = tmp_path / "records.ndjson"
    assert export_records(path, [delivery], index=0) == 1
    record = json.loads(path.read_text())
    assert record["routing_key"] == "coreits.sign.v1"
    assert record["record"]["DocumentId"] == "1"
    assert record["properties"]["headers"]["environment"] == "prod"


def test_inspector_warns_on_nested_keys_without_discarding_records():
    delivery = message({"Data": [{"notPascalCase": 1}]}, headerVersion=1)
    assert delivery.batch.warnings == ("JSON key 'notPascalCase' should use PascalCase.",)
    assert delivery.batch.records == ({"Data": [{"notPascalCase": 1}]},)


def test_filters_and_context_across_saved_capture_pages(tmp_path):
    path = tmp_path / "capture.sqlite"
    history = History(path)
    history.initialize()
    session = history.start("broker", Source("Exchange", "x.deliverystream.coreits"))
    combined = message({"active": {"Setting": 1}, "cold": {}}, kind="hds-schema", headerVersion=1)
    active = message({"Setting": 2}, kind="hds-schema-active", route_version="v2", headerVersion=1)
    cold = message({"Setting": 3}, kind="hds-schema-cold", route_version="v2", headerVersion=1)
    audit = message({"User": "user-1"}, kind="audit-log", headerVersion=1)
    data = message(
        [{"DocumentId": "1", "Timestamp": "x", "Data": {}}],
        kind="hds-data",
        route_version="v2",
        headerVersion=1,
    )
    for row in (combined, active, cold, audit, data):
        history.append(session, row)
    text, fields = parse_filter('dataset=SIGN environment=prod "dummy payload"')
    assert text == '"dummy payload"'
    assert match_fields(data, fields)
    rows = history.page(session, query="dataset=sign type=hds-data DocumentId")
    assert rows == [(5, data)]
    assert history.delivery_context(session, 2, active.envelope) == [combined]
    assert history.delivery_context(session, 5, data.envelope) == [active, cold]
    assert history.delivery_context(session, 4, audit.envelope) == [audit]
    assert topology_dataset("q.deliverystream.coreits.sign.v1") == ("coreits", "sign")
    assert topology_dataset("s.deliverystream.auditlog") == ("audit", "auditlog")

    # The filter applies before SQLite's page limit.
    with history.connect() as db:
        body = data.body
        db.executemany(
            """INSERT INTO messages(session_id, received, exchange, routing_key, body, properties, content)
               VALUES (?, ?, '', 'unrelated', ?, '{}', 'unrelated')""",
            [(session, data.received, body)] * WINDOW,
        )
    history.append(session, audit)
    assert history.page(session, after=5, query="correlation=txn-1")[0][1] == audit


@pytest.mark.e2e
async def test_delivery_views_and_production_banner(monkeypatch, tmp_path):
    broker = Profile("data", delivery_stream=True).broker()
    exchange = Source("Exchange", "x.deliverystream.coreits", "topic")
    queue = Source("Queue", "q.deliverystream.coreits.sign", "quorum")

    async def topology(self):
        return [queue, exchange, Source("Queue", "ordinary")]

    async def request(self, method, path, **kwargs):
        return {"cluster_name": "Data-Prod"} if path == "overview" else []

    async def management_list(self, path, **kwargs):
        return [{"name": queue.name, "type": "quorum", "messages_ready": 17}]

    monkeypatch.setattr(Broker, "topology", topology)
    monkeypatch.setattr(Broker, "request", request)
    monkeypatch.setattr(Broker, "management_list", management_list)
    app = BurrowApp(broker, None, settings_path=tmp_path / "settings.json")
    app.settings.output = str(tmp_path)
    app.animation_level = "none"
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert app.query_one("#production-warning", Label).display
        app.switch_view("topology")
        await pilot.pause()
        assert app.topology.query_one("#sources").row_count == 2
        app.topology.select_source_row(0)
        app.topology.open_stream()
        await pilot.pause()
        assert isinstance(app.screen, TapForm)
        assert app.screen.query_one(Input).value == "coreits.sign.#"
        await pilot.press("escape")

        audit = message([{"User": "first"}, {"User": "second"}], kind="audit-log", headerVersion=1)
        app.stream.entries.append(Entry("audit", audit, "Live capture"))
        app.stream.dirty = True
        app.stream.query_one(Input).value = "environment=prod dataset=sign"
        app.switch_view("stream")
        app.stream.refresh_stream()
        inspector = app.stream.query_one(Inspector)
        assert inspector.table.row_count == 1
        assert not inspector.query_one(".delivery-next", Button).disabled
        await pilot.pause()
        target = inspector.query_one(".delivery-next", Button)
        assert await pilot.click(
            target, offset=(target.region.width // 2, target.region.height // 2)
        )
        assert inspector.record_index == 1
        await pilot.click(".delivery-related")
        await pilot.pause()
        assert isinstance(app.screen, DeliveryContext)
        await pilot.press("escape")
        await pilot.click(".delivery-export")
        await pilot.pause()
        assert isinstance(app.screen, DeliveryExport)
        await pilot.click("#record")

        async def wait_for_file():
            while not list(tmp_path.glob("*.ndjson")):
                await asyncio.sleep(0.02)

        await asyncio.wait_for(wait_for_file(), timeout=5)
        (path,) = tmp_path.glob("*.ndjson")
        assert json.loads(path.read_text())["record"] == {"User": "second"}
        rows, _ = await app.monitor.delivery_metrics(broker)
        assert rows == [("coreits / sign", "0.02", "0.03", "0", "17", "—")]
