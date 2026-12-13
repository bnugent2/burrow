import base64
import gzip
import json
from contextlib import asynccontextmanager
from zipfile import ZipFile

from burrow.broker.client import DemoBroker
from burrow.core.decoding import decode
from burrow.core.exports import ExportControl, Plan, Target, parse_offset, run_exports
from burrow.core.models import Delivery, capture_time


def test_decoding_reverses_encodings_and_preserves_undecodable_bytes():
    payload = base64.urlsafe_b64encode(gzip.compress(b'{"order":42}')).rstrip(b"=")
    decoded = decode(payload, {"headers": {"X-Encoding": "gzip, base64url"}})
    assert decoded.export() == ("json", {"order": 42})
    failed = decode(payload, {"content_encoding": "missing"})
    assert failed.error and failed.export() == ("base64", base64.b64encode(payload).decode())
    assert parse_offset("2026-01-20T11:00:00Z").year == 2026


async def test_batch_archive_groups_records_and_preserves_plan_options(tmp_path):
    queue = Target("fulfilment.orders", "Queue", 4)
    stream = Target("commerce.audit", "Stream", 3, offset="5m")
    plan = Plan((queue, stream), str(tmp_path), workers=2, compression="zip", split=True)
    file = tmp_path / "plan.json"
    plan.save(file)
    assert Plan.load(file) == plan

    directory, results = await run_exports(DemoBroker(), plan, ExportControl.create())

    assert [result.count for result in results] == [4, 3]
    assert all(result.state == "Complete" for result in results)
    assert list(directory.iterdir()) == [directory / "capture.zip"]
    with ZipFile(directory / "capture.zip") as bundle:
        captures = [json.loads(bundle.read(name)) for name in bundle.namelist()]
    assert len(captures) == 4
    assert all(
        {item["routing_key"] for item in capture["messages"]} == {capture["meta"]["routing_key"]}
        for capture in captures
    )


async def test_dispatch_failure_preserves_partial_output_and_skips_waiting_targets(tmp_path):
    class Unreadable(DemoBroker):
        @asynccontextmanager
        async def export_messages(self, source, limit, idle):
            async def deliveries():
                yield Delivery(capture_time(), "", "orders", b"good", "{}")
                yield Delivery(
                    capture_time(), "", "orders", b"bad", '{"content_encoding":"missing"}'
                )

            yield 2, deliveries()

    targets = (Target("fulfilment.orders", "Queue"), Target("ledger.invoices", "Queue"))
    directory, results = await run_exports(
        Unreadable(),
        Plan(targets, str(tmp_path), workers=1, strict=True),
        ExportControl.create(),
    )
    assert [(result.state, result.count) for result in results] == [("Partial", 1), ("Skipped", 0)]
    (capture,) = directory.glob("*.json")
    data = json.loads(capture.read_text())
    assert data["summary"]["complete"] is False


async def test_cancel_stops_dispatch_and_releases_active_export(tmp_path):
    control = ExportControl.create()
    queue = Target("fulfilment.orders", "Queue", 50)
    stream = Target("commerce.audit", "Stream", 10)
    released = False

    class Observed(DemoBroker):
        @asynccontextmanager
        async def export_messages(self, source, limit, idle):
            nonlocal released
            try:
                async with super().export_messages(source, limit, idle) as messages:
                    yield messages
            finally:
                released = True

    def progress(result):
        if result.count == 1:
            control.stop()

    directory, results = await run_exports(
        Observed(),
        Plan((queue, stream), str(tmp_path), workers=1, compression="gzip"),
        control,
        progress,
    )
    assert released
    assert [(result.state, result.count) for result in results] == [
        ("Cancelled", 1),
        ("Skipped", 0),
    ]
    (capture,) = directory.glob("*.json.gz")
    with gzip.open(capture, "rt") as output:
        assert json.load(output)["summary"]["stop_reason"] == "Cancelled"
