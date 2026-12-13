import json

import pytest

from burrow.core.masking import MaskRule
from burrow.core.models import Delivery, Source
from burrow.query.engine import QueryMessage, run_query
from burrow.query.sql_completion import JsonField, completions, discover_fields


def suggest(marked, fields=(), *, manual=False):
    cursor = marked.index("|")
    sql = marked.replace("|", "", 1)
    return sql, completions(sql, cursor, fields, manual=manual)


@pytest.mark.parametrize(
    ("sql", "insertion"),
    [
        ("SEL|", "SELECT"),
        ("SELECT rou|ting_ke FROM messages", "routing_key"),
        ('SELECT "rou|" FROM messages', '"routing_key"'),
        ("SELECT cou| FROM messages", "count("),
        ("SELECT cou|(1) FROM messages", "count"),
        ("SELECT * FROM mess|", "messages"),
        ("SELECT 1;\nSEL|", "SELECT"),
    ],
)
def test_sql_fragments_can_replace_tokens_and_preserve_following_sql(sql, insertion):
    _, results = suggest(sql)
    assert insertion in [item.insertion for item in results.options]
    if "ting_ke" in sql:
        assert (results.start, results.end) == (7, 17)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'co|",
        "SELECT 'escaped '' co|unt'",
        "SELECT E'escaped \\' co|unt'",
        "SELECT -- co|",
        "SELECT /* nested /* comment */ co|",
        "SELECT $tag$ co|unt $tag$",
        "SELECT 12|",
    ],
)
def test_no_suggestions_inside_literals_comments_or_numbers(sql):
    assert not suggest(sql, manual=True)[1].options


def test_manual_is_available_without_a_prefix_and_comments_can_end():
    assert suggest("|", manual=True)[1].options
    assert not suggest("|")[1].options
    assert suggest("/* nested /* comment */ */\nse|")[1].options


@pytest.mark.parametrize(
    "marked",
    [
        "SELECT payload_json->>'/org|/old' FROM messages",
        "SELECT payload_json ->> '$.org|",
        "SELECT json_extract_string(payload_json, '/org|') FROM messages",
        'SELECT "payload_json"->>|',
    ],
)
def test_json_path_completion_is_executable_with_quoted_keys(marked):
    field = JsonField("payload_json", ("org/team", "O'Neil~"))
    sql, result = suggest(marked, (field, JsonField("headers", ("other",))))
    assert result.options == (result.options[0],)
    insertion = result.options[0].insertion
    assert insertion == "'/org~1team/O''Neil~0'"
    updated = sql[: result.start] + insertion + sql[result.end :]
    if not updated.endswith("messages"):
        updated += " FROM messages"
    assert run_query([message({"org/team": {"O'Neil~": "ok"}})], updated).rows == (("ok",),)


def message(value, *, headers=None):
    raw = json.dumps(value).encode()
    meta = json.dumps({"headers": headers or {}})
    delivery = Delivery("2026-12-12T00:00:00+00:00", "", "sample", raw, meta)
    return QueryMessage(1, Source("Stream", "demo"), "/", delivery)


def test_fields_use_projected_json_and_never_include_scalar_values():
    sample = message(
        {"items": [{"label": "never suggest this value"}], "private": {"hidden_key": "secret"}},
        headers={"x-burrow-mask": ["/private"], "authorization": "private token"},
    )
    fields = discover_fields([sample], (MaskRule("header", "authorization"),))
    assert JsonField("payload_json", ("items", "0", "label")) in fields
    assert JsonField("payload_json", ("private",)) in fields
    assert JsonField("headers", ("authorization",)) in fields
    assert "hidden_key" not in repr(fields)
    assert "never suggest this value" not in repr(fields)
    assert "private token" not in repr(fields)


def test_discovery_bounds_message_reads_and_field_count():
    reads = []

    def messages():
        for index in range(10_000):
            reads.append(index)
            yield message({"field": index})

    assert JsonField("payload_json", ("field",)) in discover_fields(messages())
    assert len(reads) == 64
    assert len(discover_fields([message({f"k{i}": i for i in range(500)})])) == 256
