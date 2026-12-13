import json
from datetime import datetime
from uuid import UUID

import pytest

from burrow.catalog.store import Catalog, MessageDraft
from burrow.core.masking import MaskRule
from burrow.core.models import Delivery
from burrow.dead_letters.core import (
    Death,
    discover,
    group,
    inspect,
    latest_death,
    move_problem,
    replay_items,
    replay_properties,
)
from burrow.publish.delivery import DeliveryPublish
from burrow.publish.templates import PayloadTemplate
from burrow.routing.core import normalize_snapshot


def test_dead_letter_headers_grouping_and_masked_original_route():
    headers = {
        "x-death": [
            {"reason": "rejected", "queue": "original", "exchange": "", "routing-keys": [""]},
            {"reason": "expired", "queue": "older", "exchange": "retry", "routing-keys": ["old"]},
        ],
        "x-first-death-queue": "older",
        "x-delivery-count": 4,
        "keep": 5,
        "CC": ["different"],
    }
    delivery = Delivery("", "dead", "", b"test", json.dumps({"headers": headers, "expiration": 5}))
    death = latest_death(headers)
    assert death == Death("rejected", "original", "", ("",))
    assert group((death, Death(), death)) == [(death, [1, 3]), (Death(), [2])]
    assert replay_properties(delivery) == {"headers": {"keep": 5}}
    assert replay_items((delivery,), (death,), (1,), None)[0].key == ""
    for invalid in (None, {}, {"x-death": "invalid"}, {"x-death": [5, headers["x-death"][0]]}):
        assert latest_death(invalid) == Death()
    rows = inspect((delivery,), "dlq", "/", (MaskRule("header", "x-death"),))
    assert rows[0][0] == Death()
    with pytest.raises(ValueError, match="ambiguous"):
        replay_items((delivery,), (Death("rejected", "q", "", ("a", "b")),), (1,), None)
    with pytest.raises(ValueError, match="ambiguous"):
        replay_items((delivery,), (rows[0][0],), (1,), None)


def test_policy_discovery_and_move_guards():
    data = normalize_snapshot(
        "/",
        {
            "queues": [
                {"name": "orders", "type": "classic", "policy": "dead"},
                {"name": "dlq", "type": "classic", "durable": True},
                {"name": "alternate", "type": "classic", "durable": True},
                {"name": "manual", "type": "quorum", "durable": True},
                {"name": "wrong", "type": "classic"},
                {"name": "stream", "type": "stream"},
            ],
            "policies": [
                {
                    "name": "dead",
                    "definition": {
                        "dead-letter-exchange": "dead",
                        "dead-letter-routing-key": "hit",
                    },
                }
            ],
            "exchanges": [
                {"name": "dead", "type": "topic", "arguments": {"x-alternate-exchange": "other"}},
                {"name": "other", "type": "fanout"},
            ],
            "bindings": [
                {
                    "source": "dead",
                    "destination": "dlq",
                    "destination_type": "queue",
                    "routing_key": "hit",
                },
                {
                    "source": "dead",
                    "destination": "wrong",
                    "destination_type": "queue",
                    "routing_key": "miss",
                },
                {
                    "source": "other",
                    "destination": "alternate",
                    "destination_type": "queue",
                    "routing_key": "",
                },
            ],
        },
    )
    assert discover(data, ["manual", "stream", "not-present"]) == {
        "alternate": ("orders",),
        "dlq": ("orders",),
        "manual": ("Manually marked",),
    }
    assert move_problem(data, "dlq") is None
    assert "delivery limit" in move_problem(data, "manual")
    data["unavailable"] = ["operator-policies"]
    assert "policy data" in move_problem(data, "dlq")


def test_render_json_values_and_opt_in_catalog_versions(tmp_path):
    text = (
        '{"id":{{uuid}},"again":"{{uuid}}","time":{{timestamp}},'
        '"counter":{{sequence}},"random":{{random}},"prompt":"before {{prompt:name}}"}'
    )
    template = PayloadTemplate.compile(text, json_payload=True)
    with pytest.raises(ValueError, match="for name"):
        template.render({})
    with pytest.raises(ValueError, match="Unknown"):
        PayloadTemplate.compile("{{shell}}", json_payload=False)
    with pytest.raises(ValueError, match="Invalid"):
        PayloadTemplate.compile("unclosed {{", json_payload=False)
    data = json.loads(template.render({"name": '"}]\n🧪'}, 3))
    assert data["counter"] == 3 and data["prompt"] == 'before "}]\n🧪'
    assert UUID(data["id"]).version == 4 and data["id"] == data["again"]
    assert datetime.fromisoformat(data["time"]).utcoffset().total_seconds() == 0
    assert 0 <= data["random"] < 1_000_000_000
    assert json.loads(template.render({"name": "second"}, 4))["id"] != data["id"]

    catalog = Catalog(tmp_path / "test.sqlite")
    catalog.save(MessageDraft("amqp", "", "test", "{{unknown}}", title="Literal"))
    version_one = tmp_path / "literal.json"
    catalog.export_file(version_one)
    v1 = json.loads(version_one.read_text())
    assert v1["version"] == 1 and "templated" not in v1["messages"][0]
    v1["messages"][0]["templated"] = True
    version_one.write_text(json.dumps(v1))
    imported = Catalog(tmp_path / "import.sqlite")
    imported.import_file(version_one)
    assert not imported.entries()[0].templated and imported.entries()[0].body == "{{unknown}}"
    catalog.save(MessageDraft("amqp", "", "test", text, title="Template", templated=True))
    version_two = tmp_path / "templates.json"
    catalog.export_file(version_two)
    assert json.loads(version_two.read_text())["version"] == 2
    imported.import_file(version_two)
    assert [draft.body for draft in imported.entries() if draft.templated] == [text]


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("data-log", '[{"Value":{{sequence}}},{"Value":"{{prompt:input}}"}]'),
        (
            "hds-lsj",
            '{"Value":{{sequence}},"Timestamp":"{{timestamp}}","DocumentId":"{{uuid}}","Data":{}}\n'
            '{"Value":"{{prompt:input}}","Timestamp":"{{timestamp}}","DocumentId":"{{uuid}}","Data":{}}',
        ),
    ],
)
def test_delivery_batches_keep_fields_and_render_separately(kind, text):
    spec = DeliveryPublish("", "lab.readings.v1", "burrow.lab", "test", "test", kind)
    halves = PayloadTemplate.compile(text, json_payload=True).delivery_batches(spec, 1)
    assert len(halves) == 2
    first = json.loads(halves[0][0].render({}, 1))
    second = json.loads(halves[1][0].render({"input": '"}['}, 2))
    assert (first[0] if isinstance(first, list) else first)["Value"] == 1
    assert (second[0] if isinstance(second, list) else second)["Value"] == '"}['
