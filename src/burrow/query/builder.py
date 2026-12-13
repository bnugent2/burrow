"""Compile structured workbench queries and suggest fields from masked rows."""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from burrow.core.masking import REDACTED, MaskRule
from burrow.query.engine import SCHEMA, QueryError, QueryMessage
from burrow.query.sql_completion import (
    JSON_COLUMNS,
    MAX_FIELDS,
    JsonField,
    json_fields,
    sample_rows,
)

COLUMNS = tuple(name for name, _ in SCHEMA)
TRANSFORMS = {
    "value": "Value",
    "lower": "Lowercase",
    "upper": "Uppercase",
    "length": "Text length",
    "number": "To number",
}
AGGREGATES = {
    "count_rows": "Count rows",
    "count": "Count values",
    "sum": "Sum numbers",
    "avg": "Average numbers",
    "min": "Minimum",
    "max": "Maximum",
}
COMPARISONS = {
    "eq": "Equals",
    "ne": "Does not equal",
    "contains": "Contains",
    "gt": "Number greater than",
    "lt": "Number less than",
    "missing": "Is missing",
    "present": "Is present",
}
NULL_TESTS = {"missing", "present"}


@dataclass(frozen=True)
class Field:
    column: str
    pointer: str = ""

    @property
    def label(self) -> str:
        return f"{self.column}{self.pointer}"

    @property
    def name(self) -> str:
        if self.pointer:
            return self.pointer.rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~")
        return self.column


@dataclass(frozen=True)
class Projection:
    field: Field
    alias: str
    operation: str = "value"

    @property
    def label(self) -> str:
        name = (TRANSFORMS | AGGREGATES)[self.operation]
        source = name if self.operation == "count_rows" else f"{name} · {self.field.label}"
        return f"{self.alias}  ←  {source}"


@dataclass(frozen=True)
class Filter:
    field: Field
    comparison: str
    value: str = ""

    @property
    def label(self) -> str:
        return f"{self.field.label} · {COMPARISONS[self.comparison]} {self.value}".strip()


@dataclass(frozen=True)
class BuilderSpec:
    columns: tuple[Projection, ...] = ()
    filters: tuple[Filter, ...] = ()
    order: str = ""
    descending: bool = False
    limit: int | None = None

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(item.alias for item in self.columns) or COLUMNS


@dataclass(frozen=True)
class BuilderSQL:
    sql: str
    parameters: tuple[str | int, ...]
    display_sql: str


def text_value(value: Any, limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit and "\x00" not in value


def validate_field(field: Field) -> None:
    if field.column not in COLUMNS:
        raise QueryError("Choose a workbench field.")
    pointer = field.pointer
    if not text_value(pointer, 1024) or (
        pointer
        and (
            field.column not in JSON_COLUMNS
            or not pointer.startswith("/")
            or re.search(r"~(?![01])", pointer)
        )
    ):
        raise QueryError("Enter a JSON Pointer such as /customer/region for a JSON field.")


def validate(spec: BuilderSpec) -> None:
    if len(spec.columns) > 24 or len(spec.filters) > 16:
        raise QueryError("Use up to 24 output fields and 16 filters.")
    for item in spec.columns:
        validate_field(item.field)
        if item.operation not in TRANSFORMS and item.operation not in AGGREGATES:
            raise QueryError("Choose a supported field operation.")
        if not text_value(item.alias, 80) or not item.alias.strip():
            raise QueryError("Enter an output name of up to 80 characters.")
    if len({name.casefold() for name in spec.names}) != len(spec.names):
        raise QueryError("Give each output field a different name.")
    for item in spec.filters:
        validate_field(item.field)
        if item.comparison not in COMPARISONS or not text_value(item.value, 512):
            raise QueryError("Choose a comparison and enter a value of up to 512 characters.")
        if item.comparison in {"gt", "lt"}:
            try:
                if not math.isfinite(float(item.value)):
                    raise ValueError
            except ValueError:
                raise QueryError("Enter a finite number for the comparison.") from None
    if not text_value(spec.order, 80) or (spec.order and spec.order not in spec.names):
        raise QueryError("Choose an output field for sorting.")
    if type(spec.descending) is not bool or (
        spec.limit is not None and (type(spec.limit) is not int or not 1 <= spec.limit < 2**63)
    ):
        raise QueryError("Enter a positive whole-number limit.")


def load_builder(data: dict | None) -> BuilderSpec | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise QueryError("Invalid saved builder.")
    columns = tuple(
        Projection(Field(**item["field"]), item["alias"], item["operation"])
        for item in data["columns"]
    )
    filters = tuple(
        Filter(Field(**item["field"]), item["comparison"], item["value"])
        for item in data["filters"]
    )
    spec = BuilderSpec(columns, filters, data["order"], data["descending"], data["limit"])
    validate(spec)
    return spec


def identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def literal(value: str | int) -> str:
    return str(value) if isinstance(value, int) else "'" + value.replace("'", "''") + "'"


def compile_builder(spec: BuilderSpec) -> BuilderSQL:
    validate(spec)
    parameters: list[str | int] = []

    def bind(value: str | int) -> str:
        parameters.append(value)
        return "?"

    sql = build_sql(spec, bind)
    return BuilderSQL(sql, tuple(parameters), build_sql(spec, literal))


def build_sql(spec: BuilderSpec, value: Callable[[str | int], str]) -> str:
    def expression(field: Field) -> str:
        column = identifier(field.column)
        return f"json_extract_string({column}, {value(field.pointer)})" if field.pointer else column

    def projected(item: Projection) -> str:
        operation = item.operation
        if operation == "count_rows":
            return "count(*)"
        field = expression(item.field)
        if operation in {"lower", "upper", "length"}:
            return f"{operation}(CAST({field} AS VARCHAR))"
        if operation == "number":
            return f"TRY_CAST({field} AS DOUBLE)"
        if operation in {"sum", "avg"}:
            return f"{operation}(TRY_CAST({field} AS DOUBLE))"
        if operation in {"count", "min", "max"}:
            return f"{operation}({field})"
        return field

    def condition(item: Filter) -> str:
        field = expression(item.field)
        op = item.comparison
        if op in NULL_TESTS:
            return f"{field} IS {'NOT ' if op == 'present' else ''}NULL"
        argument = value(item.value)
        if op == "contains":
            return f"contains(lower(CAST({field} AS VARCHAR)), lower({argument}))"
        if op in {"gt", "lt"}:
            operator = ">" if op == "gt" else "<"
            return f"TRY_CAST({field} AS DOUBLE) {operator} CAST({argument} AS DOUBLE)"
        return f"CAST({field} AS VARCHAR) {'=' if op == 'eq' else '<>'} {argument}"

    columns = [f"{projected(item)} AS {identifier(item.alias)}" for item in spec.columns]
    lines = ["SELECT " + (",\n       ".join(columns) if columns else "*"), "FROM messages"]
    if spec.filters:
        lines.append("WHERE " + "\n  AND ".join(condition(item) for item in spec.filters))
    if any(item.operation in AGGREGATES for item in spec.columns):
        keys = [
            str(index)
            for index, item in enumerate(spec.columns, 1)
            if item.operation not in AGGREGATES
        ]
        if keys:
            lines.append("GROUP BY " + ", ".join(keys))
    if spec.order:
        direction = "DESC" if spec.descending else "ASC"
        ordinal = spec.names.index(spec.order) + 1
        lines.append(f"ORDER BY {ordinal} {direction} NULLS LAST")
    if spec.limit is not None:
        lines.append(f"LIMIT {value(spec.limit)}")
    return "\n".join(lines)


def suggest(
    messages: Iterable[QueryMessage], rules: tuple[MaskRule, ...]
) -> dict[Field, tuple[str, ...]]:
    suggestions: dict[Field, dict[str, None]] = {Field(name): {} for name in COLUMNS}
    budget = 512 * 1024

    def add(field: Field, raw: Any) -> None:
        if field not in suggestions:
            if len(suggestions) >= MAX_FIELDS:
                return
            suggestions[field] = {}
        values = suggestions[field]
        if len(values) >= 8 or not isinstance(raw, (str, bool, int, float)):
            return
        if type(raw) is float and not math.isfinite(raw):
            return
        text = raw if isinstance(raw, str) else json.dumps(raw)
        if (
            text
            and len(text) <= 100
            and text.isprintable()
            and text != REDACTED
            and re.fullmatch(r"[a-f0-9]{64}", text) is None
        ):
            values[text] = None

    with closing(sample_rows(messages, rules, declarations=True)) as rows:
        for projected in rows:
            for column in COLUMNS:
                raw = projected[column]
                if column in JSON_COLUMNS:
                    if not raw or len(raw) > min(budget, 128 * 1024):
                        continue
                    budget -= len(raw)
                    data = json.loads(raw)
                    for path in json_fields(data):
                        entry = data
                        for part in path:
                            entry = entry[int(part)] if isinstance(entry, list) else entry[part]
                        add(Field(column, JsonField(column, path).pointer), entry)
                elif column != "decoded_text":
                    add(Field(column), raw)
    return {field: tuple(values) for field, values in suggestions.items()}
