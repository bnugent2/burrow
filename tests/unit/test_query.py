import gzip
import json
import threading

import duckdb
import pytest

from burrow.core.config import Profile
from burrow.core.history import History
from burrow.core.masking import MaskRule
from burrow.core.models import Delivery, Source
from burrow.query.engine import (
    QueryError,
    QueryMessage,
    ResultLayout,
    StreamBuffer,
    project,
    run_query,
    saved_messages,
)
from burrow.query.export import export_result

STAMP = "2026-12-12T00:00:00+00:00"


def message(key=1, *, body=b'{"customer":{"email":"private@example.test"},"qty":2}', headers=None):
    return QueryMessage(
        key,
        Source("Stream", "orders"),
        "/orders",
        Delivery(STAMP, "orders", "order.created", body, json.dumps({"headers": headers or {}})),
    )


def test_saved_session_query_uses_routing_metadata_and_nested_json(tmp_path):
    store = History(tmp_path / "captures.sqlite")
    store.initialize()
    session = store.start("amqps://broker.test:5671/%2Forders", Source("Stream", "orders"))
    store.append(session, message().delivery)
    watermark = store.query_watermark(session)
    store.append(session, message(2).delivery)
    result = run_query(
        saved_messages(store, session, watermark),
        "SELECT routing_key, payload_json->>'$.customer.email' AS email, vhost FROM messages "
        "WHERE routing_key = 'order.created' AND (payload_json->>'$.qty')::INT = 2; -- valid",
        (MaskRule("json", "/customer/email"),),
    )
    assert result.rows == (("order.created", "[redacted]", "/orders"),)
    assert result.columns == ("routing_key", "email", "vhost")
    assert not result.truncated
    store.delete(session)
    with pytest.raises(QueryError, match="deleted"):
        run_query(saved_messages(store, session, watermark), "SELECT * FROM messages")


def test_masking_precedes_filtering_and_is_additive():
    record = message(headers={"X-Burrow-Mask": ["/qty"], "token": "another-secret"})
    rules = (
        MaskRule("json", "/customer/email"),
        MaskRule("json", "/qty", "hash"),
        MaskRule("header", "Token"),
    )
    result = run_query(
        [record],
        "SELECT payload_json->>'$.customer.email' AS alias, decoded_text, headers, "
        "payload_json->>'$.qty' AS qty FROM messages",
        rules,
    )
    assert result.rows[0][0] == "[redacted]"
    assert result.rows[0][3] == "[redacted]"
    assert "[redacted]" in result.rows[0][2]
    assert "private@example.test" not in str(result)
    assert "another-secret" not in str(result)
    found = run_query(
        [record],
        "SELECT count(*) FROM messages WHERE decoded_text LIKE '%@example.test%'",
        rules,
    )
    assert found.rows == ((0,),)


def test_bad_payload_is_queryable_by_metadata_and_no_body_is_exposed():
    record = message(body=b"\xff private", headers={"x-burrow-mask": ["/id"]})
    data = project(record)
    assert data["routing_key"] == "order.created"
    assert data["decode_status"] == "undecodable"
    assert data["decoded_text"] is None and data["payload_json"] is None


def test_masked_decoded_text_is_regenerated_and_bad_declaration_hides_body():
    body = gzip.compress(message().delivery.body)
    row = project(
        message(
            body=body, headers={"content-encoding": "gzip", "x-burrow-mask": '["/customer/email"]'}
        )
    )
    assert "private@example.test" not in row["decoded_text"]
    assert row["decode_status"] == "json"
    assert project(message(headers={"x-burrow-mask": "invalid"}))["payload_json"] is None


def test_disables_external_reads_writes_and_multiple_statements(tmp_path):
    source = tmp_path / "local.csv"
    source.write_text("secret\nprivate\n")
    target = tmp_path / "output.csv"
    for sql in (
        f"SELECT * FROM read_csv('{source}')",  # noqa: S608 - synthetic fixture path
        f"COPY (SELECT 1) TO '{target}'",
        "SELECT 1; SELECT 2",
        "SET enable_external_access = true",
        "INSTALL json",
    ):
        with pytest.raises(QueryError):
            run_query([], sql)
    assert not target.exists()


def test_cancel_timeout_and_row_cap():
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(QueryError, match="cancelled"):
        run_query([], "SELECT 1", cancelled=cancel)
    with pytest.raises(QueryError, match="timed out"):
        run_query([], "SELECT sum(sin(i)) FROM range(10000000000) t(i)", timeout=0.02)
    result = run_query([], "SELECT * FROM range(3)", max_rows=2)
    assert result.rows == ((0,), (1,)) and result.truncated


def test_live_buffer_drops_oldest_and_rejects_oversize():
    buffer = StreamBuffer(max_rows=2, max_bytes=750)
    for i in range(4):
        record = message(i, body=b'{"id":1}')
        buffer.append(record.source, "/orders", record.delivery)
    large = message(body=b"x" * 1000)
    buffer.append(large.source, "/orders", large.delivery)
    assert [row.key for row in buffer.snapshot()] == [3, 4]
    assert buffer.received == 5 and buffer.dropped == 3
    assert buffer.size <= buffer.max_bytes


def test_layout_applies_before_truncation_and_export(tmp_path):
    layout = ResultLayout((2, 1), sort=1, descending=True, filter_column=2, contains="OK")
    result = run_query(
        [],
        "SELECT * FROM (VALUES (2,'=OK'),(1,'ok'),(3,'other')) t(id, label)",
        layout=layout,
    )
    assert result.columns == ("label", "id")
    assert result.rows == (("=OK", 2), ("ok", 1))
    for suffix in ("csv", "jsonl", "parquet"):
        target = tmp_path / f"output.{suffix}"
        assert (
            export_result(target, result.columns, result.types, result.rows, check=lambda: None)
            == 2
        )
        with pytest.raises(FileExistsError):
            export_result(target, result.columns, result.types, result.rows, check=lambda: None)
    assert (tmp_path / "output.csv").read_text().splitlines() == ["label,id", "'=OK,2", "ok,1"]
    assert json.loads((tmp_path / "output.jsonl").read_text().splitlines()[0]) == {
        "label": "=OK",
        "id": 2,
    }
    with duckdb.connect() as db:
        assert db.read_parquet(str(tmp_path / "output.parquet")).fetchall() == [
            ("=OK", 2),
            ("ok", 1),
        ]


@pytest.mark.parametrize(
    ("cluster", "environment", "risk"),
    [
        ("", "auto", True),
        ("rabbit-qa-1", "auto", False),
        ("rabbit-prod-1", "non-production", True),
        ("rabbit-qa-1", "production", True),
        ("", "non-production", False),
    ],
)
def test_production_risk_uses_config_and_cluster_evidence(cluster, environment, risk):
    broker = Profile("connection", cluster_name=cluster, environment=environment).broker()
    assert broker.production_risk is risk
