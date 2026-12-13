from dataclasses import asdict, replace

import pytest

from burrow.core.masking import MaskRule
from burrow.core.models import Delivery, Source, capture_time
from burrow.query.builder import (
    BuilderSpec,
    Field,
    Filter,
    Projection,
    compile_builder,
    load_builder,
    suggest,
)
from burrow.query.engine import QueryError, QueryMessage, ResultLayout, run_query


def sample(key: int, body: bytes, properties: str = "{}") -> QueryMessage:
    source = Source("Stream", "orders")
    return QueryMessage(
        key, source, "/", Delivery(capture_time(), "orders", "order.paid", body, properties)
    )


def test_builder_binds_values_and_quoted_paths_then_matches_generated_sql():
    message = sample(1, b"""{"co's/name":"O'Brien","count":3}""")
    field = Field("payload_json", "/co's~1name")
    spec = BuilderSpec(
        columns=(
            Projection(field, 'client "name"', "upper"),
            Projection(Field("payload_json", "/count"), "total", "sum"),
        ),
        filters=(Filter(field, "eq", "O'Brien"),),
        order="total",
        descending=True,
        limit=2,
    )
    compiled = compile_builder(spec)
    assert "O'Brien" not in compiled.sql
    assert 'AS "client ""name"""' in compiled.display_sql
    assert compiled.parameters == ("/co's~1name", "/count", "/co's~1name", "O'Brien", 2)
    layout = ResultLayout(filter_column=1, contains="BRIEN")
    bound = run_query([message], compiled.sql, parameters=compiled.parameters, layout=layout)
    opened = run_query([message], compiled.display_sql, layout=layout)
    assert bound == opened
    assert bound.rows == (("O'BRIEN", 3.0),)
    assert load_builder(asdict(spec)) == spec


def test_builder_treats_filter_input_as_a_value():
    field = Field("routing_key")
    spec = BuilderSpec(filters=(Filter(field, "eq", "' OR true --"),))
    statement = compile_builder(spec)
    messages = [sample(1, b"{}")]
    assert not run_query(messages, statement.sql, parameters=statement.parameters).rows
    assert not run_query(messages, statement.display_sql).rows


def test_builder_rejects_invalid_operations_aliases_and_limits():
    field = Field("routing_key")
    spec = BuilderSpec(columns=(Projection(field, "Key"),))
    for invalid in (
        replace(spec, columns=(*spec.columns, Projection(field, "key"))),
        replace(spec, columns=(Projection(field, "key", "arbitrary()"),)),
        replace(spec, filters=(Filter(Field("payload_json", "/broken~2"), "eq", "a"),)),
        replace(spec, filters=(Filter(field, "gt", "NaN"),)),
        replace(spec, limit=0),
        replace(spec, order="missing"),
    ):
        with pytest.raises(QueryError):
            compile_builder(invalid)


def test_builder_suggestions_only_offer_unmasked_scalar_values():
    message = sample(
        1,
        b'{"email":"private","region":"North","nested":{"token":"removed"}}',
        '{"headers":{"authorization":"credential","x-burrow-mask":["/nested/token"]}}',
    )
    choices = suggest(
        [message],
        (
            MaskRule("json", "/email", "hash"),
            MaskRule("header", "authorization"),
            MaskRule("column", "routing_key"),
        ),
    )
    assert choices[Field("payload_json", "/region")] == ("North",)
    for field in (
        Field("payload_json", "/email"),
        Field("payload_json", "/nested"),
        Field("payload_json", "/nested/token"),
        Field("headers", "/authorization"),
        Field("routing_key"),
        Field("decoded_text"),
    ):
        assert not choices[field]
    assert Field("headers", "/x-burrow-mask") not in choices
