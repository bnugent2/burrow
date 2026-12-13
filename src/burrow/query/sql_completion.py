"""SQL editor suggestions and bounded discovery of projected JSON field names."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Generator, Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from itertools import islice
from typing import Any

from burrow.core.masking import MaskRule
from burrow.query.engine import SCHEMA, QueryMessage, project

KEYWORDS = (
    "SELECT",
    "FROM",
    "WHERE",
    "AS",
    "AND",
    "OR",
    "NOT",
    "NULL",
    "IS NULL",
    "IS NOT NULL",
    "GROUP BY",
    "ORDER BY",
    "HAVING",
    "LIMIT",
    "OFFSET",
    "ASC",
    "DESC",
    "DISTINCT",
    "BETWEEN",
    "IN",
    "LIKE",
    "ILIKE",
    "CASE",
    "WHEN",
    "THEN",
    "ELSE",
    "END",
    "WITH",
    "UNION",
    "JOIN",
    "LEFT JOIN",
    "INNER JOIN",
    "ON",
    "OVER",
    "PARTITION BY",
)
FUNCTIONS = (
    "avg",
    "cast",
    "coalesce",
    "concat",
    "count",
    "date_trunc",
    "length",
    "lower",
    "max",
    "min",
    "regexp_matches",
    "round",
    "strftime",
    "sum",
    "try_cast",
    "upper",
    "json_array_length",
    "json_extract",
    "json_extract_string",
    "json_keys",
    "json_type",
)
JSON_COLUMNS = ("payload_json", "headers", "properties")
MAX_FIELDS = 256
MAX_OPTIONS = 8
MAX_EDITOR_CHARS = 32_768
_TOKEN = re.compile(r"--|/\*|(?<![\w$])[eE]'|'|\"|\$(?:[a-zA-Z_]\w*)?\$|[\w$]+")
_BLOCK = re.compile(r"/\*|\*/")
_NEWLINE = re.compile(r"[\r\n]")
JSON_ACCESS = re.compile(
    r'(?<![\w$])(?:"?(payload_json|headers|properties)"?\s*->>?'
    r'|json_extract(?:_string)?\s*\(\s*"?(payload_json|headers|properties)"?\s*,)\s*$',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class JsonField:
    column: str
    path: tuple[str, ...]

    @property
    def pointer(self) -> str:
        return "".join("/" + part.replace("~", "~0").replace("/", "~1") for part in self.path)


@dataclass(frozen=True)
class Completion:
    label: str
    kind: str
    insertion: str


@dataclass(frozen=True)
class CompletionList:
    start: int
    end: int
    options: tuple[Completion, ...]
    json_column: str | None = None


def json_fields(value: object, path: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    if len(path) >= 8:
        return
    if isinstance(value, dict):
        children = value.items()
    elif isinstance(value, list):
        children = ((str(index), item) for index, item in enumerate(value[:8]))
    else:
        return
    for key, item in children:
        if len(key) > 128 or any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in key):
            continue
        child = (*path, key)
        yield child
        yield from json_fields(item, child)


def sample_rows(
    messages: Iterable[QueryMessage],
    rules: tuple[MaskRule, ...] = (),
    *,
    declarations: bool = True,
) -> Generator[dict[str, Any]]:
    """Project a small sample through the same masking boundary as SQL."""
    wire_budget = 2 * 1024**2
    source = iter(messages)
    try:
        for message in islice(source, 64):
            delivery = message.delivery
            size = len(delivery.body) + len(delivery.properties.encode("utf-8"))
            if size > min(wire_budget, 256 * 1024):
                continue
            wire_budget -= size
            yield project(message, rules, use_declarations=declarations)
            if wire_budget == 0:
                break
    finally:
        if isinstance(source, Generator):
            source.close()


def discover_fields(
    messages: Iterable[QueryMessage],
    rules: tuple[MaskRule, ...] = (),
    *,
    declarations: bool = True,
) -> tuple[JsonField, ...]:
    """Sample a bounded prefix and retain paths from the same projection SQL sees."""
    fields: dict[JsonField, None] = {}
    json_budget = 512 * 1024
    with closing(sample_rows(messages, rules, declarations=declarations)) as rows:
        for projected in rows:
            for column in JSON_COLUMNS:
                data = projected[column]
                if not data or len(data) > min(json_budget, 128 * 1024):
                    continue
                json_budget -= len(data)
                for path in json_fields(json.loads(data)):
                    fields[JsonField(column, path)] = None
                    if len(fields) == MAX_FIELDS:
                        return tuple(fields)
            if json_budget == 0:
                break
    return tuple(fields)


def _block_end(sql: str, start: int) -> int | None:
    depth = 1
    for match in _BLOCK.finditer(sql, start + 2):
        depth += 1 if match[0] == "/*" else -1
        if depth == 0:
            return match.end()
    return None


def _quoted_end(sql: str, start: int, marker: str) -> int | None:
    escape = len(marker) == 2 and marker[0] in "eE"
    quote = marker[-1]
    position = start + len(marker)
    while position < len(sql):
        if escape and sql[position] == "\\":
            position += 2
        elif sql[position] == quote:
            if sql[position + 1 : position + 2] != quote:
                return position + 1
            position += 2
        else:
            position += 1
    return None


def _fragment(sql: str, cursor: int) -> tuple[int, int, str, str] | None:
    """Find the lexeme at the caret, ignoring text inside SQL comments and literals."""
    position = 0
    while (match := _TOKEN.search(sql, position)) and match.start() < cursor:
        start, position = match.span()
        lexeme = match[0]
        if lexeme == "--":
            newline = _NEWLINE.search(sql, position)
            if newline is None or cursor <= newline.start():
                return None
            position = newline.end()
            continue
        if lexeme == "/*":
            end = _block_end(sql, start)
            if end is None or cursor < end:
                return None
            position = end
            continue
        if len(lexeme) > 1 and lexeme.startswith("$") and lexeme.endswith("$"):
            closing = sql.find(lexeme, position)
            if closing == -1 or cursor < closing + len(lexeme):
                return None
            position = closing + len(lexeme)
            continue
        if lexeme.endswith(("'", '"')):
            end = _quoted_end(sql, start, lexeme)
            if end is None or cursor < end:
                quote = lexeme[-1]
                return start, end or cursor, sql[position:cursor].replace(quote * 2, quote), quote
            position = end
        elif cursor <= position:
            return start, position, sql[start:cursor], ""
    return cursor, cursor, "", ""


def completions(
    sql: str,
    cursor: int,
    fields: tuple[JsonField, ...] = (),
    *,
    manual: bool = False,
) -> CompletionList:
    if len(sql) > MAX_EDITOR_CHARS or not 0 <= cursor <= len(sql):
        return CompletionList(cursor, cursor, ())
    fragment = _fragment(sql, cursor)
    if fragment is None:
        return CompletionList(cursor, cursor, ())
    start, end, prefix, quote = fragment
    access = JSON_ACCESS.search(sql[:start])
    if access and quote != '"':
        column = (access[1] or access[2]).casefold()
        candidates = []
        for field in fields:
            if field.column != column:
                continue
            pointer = field.pointer
            dotted = "$." + ".".join(field.path)
            if not prefix or pointer.startswith(prefix) or dotted.startswith(prefix):
                candidates.append(
                    Completion(pointer, "JSON field", "'" + pointer.replace("'", "''") + "'")
                )
        return CompletionList(
            start, end, tuple(sorted(candidates, key=lambda item: item.label)[:MAX_OPTIONS]), column
        )
    if quote == "'" or (not prefix and not manual) or (prefix and prefix[0].isdigit()):
        return CompletionList(start, end, ())

    columns = ("messages", *(name for name, _ in SCHEMA))
    candidates = [
        Completion(
            name, "Table" if name == "messages" else "Column", f'"{name}"' if quote else name
        )
        for name in columns
    ]
    if not quote:
        candidates.extend(Completion(name, "Keyword", name) for name in KEYWORDS)
        suffix = "" if sql[end:].lstrip().startswith("(") else "("
        candidates.extend(Completion(name, "Function", name + suffix) for name in FUNCTIONS)
    needle = prefix.casefold()
    matches = [
        item
        for item in candidates
        if item.label.casefold().startswith(needle)
        and (manual or item.insertion.casefold() != needle)
    ]
    matches.sort(key=lambda item: (item.label.casefold() != needle, item.label.casefold()))
    return CompletionList(start, end, tuple(matches[:MAX_OPTIONS]))
