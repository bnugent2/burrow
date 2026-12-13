import json

import pytest

from burrow.core.masking import MaskRule
from burrow.core.models import Delivery, Source
from burrow.query.engine import QueryMessage
from burrow.routing.core import binding_result, dry_run, normalize_snapshot
from burrow.routing.filter import RoutingFilter
from burrow.ui.message_diff import DEFAULT_IGNORED, message_diff


def test_routing_filter_matches_exact_keys_and_topic_patterns():
    selection = RoutingFilter(("", "literal.*"), ("order.*", "received.#"))
    assert all(
        map(selection.matches, ("", "literal.*", "order.created", "received", "received.a.b"))
    )
    assert not any(map(selection.matches, ("literal.sale", "order", "order.created.today")))
    assert RoutingFilter().matches("any")


@pytest.mark.parametrize(
    ("mode", "headers", "expected"),
    [
        ("all", {"team": "a"}, True),
        ("all", {"team": 1}, False),
        ("any", {"x-env": "dev"}, False),
        ("any-with-x", {"x-env": "dev"}, True),
        ("all-with-x", {"team": "a"}, False),
        ("all-with-x", {"team": "a", "x-env": "dev"}, True),
    ],
)
def test_headers_match_modes(mode, headers, expected):
    matched, explanation = binding_result(
        "headers", "", "", {"x-match": mode, "team": "a", "x-env": None}, headers
    )
    assert matched is expected and f"x-match={mode}" in explanation


def test_route_dry_run_explains_transitive_matches_alternate_and_cycles():
    def bind(source, destination, pattern="", kind="queue"):
        return dict(
            source=source, destination=destination, routing_key=pattern, destination_type=kind
        )

    snapshot = normalize_snapshot(
        "/test",
        {
            "exchanges": [
                {"name": "entry", "type": "direct", "policy": "fallback"},
                {"name": "events", "type": "topic"},
                {"name": "archive", "type": "fanout"},
                {"name": "mirror", "type": "x-consistent-hash"},
                {"name": "internal", "type": "fanout", "internal": True},
            ],
            "queues": [{"name": "orders"}, {"name": "park"}],
            "bindings": [
                bind("entry", "events", "order.created", "exchange"),
                bind("entry", "mirror", "order.created", "exchange"),
                bind("entry", "internal", "order.created", "exchange"),
                bind("internal", "orders"),
                bind("events", "entry", "order.#", "exchange"),
                bind("events", "orders", "order.*"),
                bind("events", "park", "invoice.*"),
                bind("archive", "park"),
            ],
            "policies": [{"name": "fallback", "definition": {"alternate-exchange": "archive"}}],
        },
    )
    binding = dry_run(snapshot, "entry", "order.created", {})
    assert binding.destinations == ["orders"]
    assert any("cycle" in note for note in binding.notes)
    assert any("unpredictable" in note for note in binding.notes)
    assert any(
        item.exchange == "events" and item.destination == "park" and not item.matched
        for item in binding.bindings
    )
    alternate = dry_run(snapshot, "entry", "unmatched", {})
    assert alternate.destinations == ["park"]
    assert any("alternate" in note for note in alternate.notes)
    assert dry_run(snapshot, "", "orders", {}).bindings[0].matched
    assert not dry_run(snapshot, "", "missing", {}).bindings[0].matched
    assert "internal" in dry_run(snapshot, "internal", "anything", {}).notes[0]


def message(key, body, properties=None):
    return QueryMessage(
        key,
        Source("Queue", "orders"),
        "/",
        Delivery(str(key), "events", "order.created", body, json.dumps(properties or {})),
    )


def test_diff_combines_masks_and_ignores_paths_across_type_changes():
    first = message(
        1,
        b'{"card":"first-secret","status":"open","detail":{"ignore":"gone","note":"old"}}',
        {
            "headers": {"x-burrow-mask": ["/card"], "Authorization": "first-token"},
            "message_id": "1",
        },
    )
    second = message(
        2,
        b'{"card":"second-secret","status":"closed","detail":"replaced"}',
        {"headers": {"Authorization": "second-token"}, "message_id": "2"},
    )
    result = message_diff(
        first,
        second,
        (MaskRule("header", "authorization"),),
        (*DEFAULT_IGNORED, "/payload/detail/ignore"),
    )
    assert result.mode == "json"
    assert {item["path"] for item in result.changes} == {
        "/payload/status",
        "/payload/detail/note",
        "/payload/detail",
    }
    assert not any(value in repr(result) for value in ("secret", "token", "gone"))


def test_diff_can_compare_text_and_binary_without_bypassing_a_body_mask():
    left, right = message(1, b"old status"), message(2, b"new status")
    assert message_diff(left, right).changes == (
        {"path": "/payload", "before": "old status", "after": "new status"},
    )
    left, right = message(1, b"\xff\x01"), message(2, b"\xff\x02")
    result = message_diff(left, right)
    assert result.mode == "bytes" and "hex at offset 1" in repr(result)
    hidden = message_diff(left, right, (MaskRule("json", "/secret"),))
    assert hidden.mode == "masked" and not hidden.changes
