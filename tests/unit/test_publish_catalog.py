import json
from dataclasses import replace

import pytest

from burrow.catalog.store import Catalog, MessageDraft


def test_catalog_round_trip_preserves_message_and_delivery_options(tmp_path):
    original = Catalog(tmp_path / "messages.sqlite3")
    items = [
        MessageDraft(
            "amqp",
            "",
            "orders",
            "hello",
            {"format": "text", "properties": '{"headers":{"source":"test"}}'},
            title="Order",
            group="Fixtures",
            description="Send a test order",
        ),
        MessageDraft(
            "delivery",
            "x.deliverystream.docs",
            "docs.event.v1",
            "{}",
            {"format": "audit-log", "env": "test", "gzip": True, "rate": "2"},
            title="Audit",
            group="Fixtures",
        ),
    ]
    original.save_many(items)
    original.save(replace(items[0], description="Updated"))
    collection = tmp_path / "samples.json"
    assert original.export_file(collection) == 2
    with pytest.raises(FileExistsError):
        original.export_file(collection)
    other = Catalog(tmp_path / "second.sqlite3")
    assert other.import_file(collection) == 2
    assert [item.options for item in other.entries()] == [
        item.options for item in original.entries()
    ]
    assert [item.description for item in other.entries()] == ["", "Updated"]
    assert {item.key for item in other.entries()}.isdisjoint(
        item.key for item in original.entries()
    )
    key = original.entries()[0].key
    original.delete(key)
    assert [item.title for item in original.entries()] == ["Order"]


def test_invalid_import_leaves_catalog_unmodified(tmp_path):
    catalog = Catalog(tmp_path / "messages.sqlite3")
    path = tmp_path / "invalid.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "messages": [
                    {
                        "kind": "amqp",
                        "title": "Valid",
                        "exchange": "",
                        "routing_key": "",
                        "body": "{}",
                    },
                    {
                        "kind": "amqp",
                        "title": "Invalid",
                        "exchange": "",
                        "routing_key": "",
                        "body": "{}",
                        "options": {"password": "not a catalog field"},
                    },
                ],
            }
        )
    )
    with pytest.raises(ValueError, match="unsupported options"):
        catalog.import_file(path)
    assert catalog.entries() == []
