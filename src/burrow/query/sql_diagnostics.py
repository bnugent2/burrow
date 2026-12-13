"""Check workbench SQL against an empty schema and report safe source ranges."""

from __future__ import annotations

import re
import threading
from bisect import bisect_left
from collections.abc import Iterator
from dataclasses import dataclass
from difflib import get_close_matches
from itertools import accumulate, islice
from time import monotonic

import duckdb
from rich.cells import cell_len

from burrow.query.engine import DEFAULT_MEMORY, SCHEMA, query_sandbox
from burrow.query.sql_completion import FUNCTIONS, JSON_ACCESS, MAX_EDITOR_CHARS, JsonField

MAX_STATEMENTS = 32
CHECK_TIMEOUT = 2
_PREPARE = "PREPARE burrow_sql_check AS\n"
_LOCATION = re.compile(r"^LINE (\d+): (.*)\r?\n( +)(\^+)", re.MULTILINE)
_IDENTIFIER = re.compile(r'(?:"(?:[^"]|"")+"|[^\W\d][\w$]*)')
_UNBOUND = (
    (
        re.compile(
            r'^Binder Error: (?:Referenced column "|Values list .* does not have a column named ")([^"]+)"'
        ),
        "column",
        tuple(name for name, _ in SCHEMA),
    ),
    (
        re.compile(
            r'^Catalog Error: Table with name (.+?) does not exist!|^Binder Error: Referenced table "([^"]+)" not found'
        ),
        "table",
        ("messages",),
    ),
    (
        re.compile(
            r"^Catalog Error: (?:Scalar |Aggregate |Table )?Function with name (.+?) does not exist!"
        ),
        "function",
        FUNCTIONS,
    ),
)
_JSONPATH_STEP = re.compile(r'\.(?:([\w-]+)|"((?:[^"\\]|\\.)*)")|\[(\d+)\]')


@dataclass(frozen=True)
class SqlIssue:
    start: int
    end: int
    message: str
    warning: bool = False
    replacement: str | None = None


def sql_tokens(sql: str) -> list[tuple[int, duckdb.token_type]]:
    # DuckDB's Python tokenizer reports UTF-8 byte positions.
    byte_offsets = list(accumulate((len(char.encode("utf-8")) for char in sql), initial=0))
    return [(bisect_left(byte_offsets, offset), kind) for offset, kind in duckdb.tokenize(sql)]


def statements(sql: str) -> Iterator[tuple[int, str]]:
    start = 0
    for index, kind in sql_tokens(sql):
        if kind == duckdb.token_type.operator and sql[index] == ";":
            fragment = sql[start:index]
            if trimmed := fragment.strip():
                yield start + len(fragment) - len(fragment.lstrip()), trimmed
            start = index + 1
    fragment = sql[start:]
    if trimmed := fragment.strip():
        yield start + len(fragment) - len(fragment.lstrip()), trimmed


def _column_at_cells(line: str, cells: int) -> int | None:
    current = 0
    for index, char in enumerate(line):
        if current == cells:
            return index
        current += cell_len(char)
        if current > cells:
            return None
    return len(line) if current == cells else None


def _error_range(message: str, statement: str, added_lines: int) -> tuple[int, int] | None:
    match = _LOCATION.search(message)
    if match is None:
        return None
    number, excerpt, spaces, carets = match.groups()
    lines = statement.splitlines(keepends=True)
    row = int(number) - added_lines - 1
    if not 0 <= row < len(lines):
        return None
    line = lines[row].rstrip("\r\n")
    if excerpt.rstrip("\r") != line:
        return None
    column = len(spaces) - len(f"LINE {number}: ")
    start = _column_at_cells(line, column)
    end = _column_at_cells(line, column + len(carets))
    if start is None or end is None or start == end:
        return None
    offset = sum(map(len, lines[:row]))
    return offset + start, offset + end


def _binding_issue(error: duckdb.Error, index: int, sql: str, *, prepared: bool) -> SqlIssue:
    raw = str(error)
    bounds = _error_range(raw, sql, int(prepared))
    start, end = bounds or (0, len(sql))

    for pattern, kind, candidates in _UNBOUND:
        match = pattern.match(raw)
        if match is None:
            continue
        name = next(group.casefold() for group in match.groups() if group is not None)
        spellings = (
            [
                token
                for token in _IDENTIFIER.finditer(sql, start, end)
                if token[0].strip('"').casefold() == name
            ]
            if bounds
            else []
        )
        if len(spellings) == 1:
            spelling = spellings[0]
            start, end = spelling.span()
            names = get_close_matches(name, candidates, n=1, cutoff=0.65)
            if names:
                replacement = f'"{names[0]}"' if spelling[0].startswith('"') else names[0]
                return SqlIssue(
                    index + start,
                    index + end,
                    f"Unknown {kind}. Did you mean {replacement}?",
                    replacement=replacement,
                )
        return SqlIssue(index + start, index + end, f"Unknown {kind}.")

    if isinstance(error, duckdb.ParserException):
        message = "SQL syntax error. Check the highlighted text."
    elif isinstance(error, duckdb.PermissionException):
        message = "This operation is blocked by the workbench sandbox."
    elif isinstance(error, duckdb.BinderException):
        message = "DuckDB could not bind this expression. Check its names and argument types."
    else:
        message = "DuckDB could not check this statement."
    return SqlIssue(index + start, index + end, message)


def _json_path(value: str) -> tuple[str, ...] | None:
    if value.startswith("/"):
        return tuple(part.replace("~1", "/").replace("~0", "~") for part in value[1:].split("/"))
    if not value.startswith("$"):
        return (value,) if value else None
    # Only warn for paths we can interpret exactly. Wildcards and back indexes are valid SQL.
    parts = []
    end = 1
    while match := _JSONPATH_STEP.match(value, end):
        plain, quoted, array_index = match.groups()
        if quoted is not None and "\\" in quoted:
            return None
        parts.append(plain if plain is not None else quoted if quoted is not None else array_index)
        end = match.end()
    return tuple(parts) if parts and end == len(value) else None


def _path_warnings(sql: str, start: int, fields: tuple[JsonField, ...]) -> Iterator[SqlIssue]:
    if not fields:
        return
    paths = {(item.column, item.path) for item in fields}
    columns = {item.column for item in fields}
    positions = sql_tokens(sql)
    real_tokens = {index for index, kind in positions if kind != duckdb.token_type.comment}
    for position, (index, kind) in enumerate(positions):
        if kind != duckdb.token_type.string_const or sql[index] != "'":
            continue
        access = JSON_ACCESS.search(sql[:index])
        if access is None or access.start() not in real_tokens:
            continue
        column = (access[1] or access[2]).casefold()
        if column not in columns:
            continue
        next_token = positions[position + 1][0] if position + 1 < len(positions) else len(sql)
        literal = sql[index:next_token].rstrip()
        path = _json_path(literal[1:-1].replace("''", "'"))
        if path is not None and (column, path) not in paths:
            yield SqlIssue(
                start + index,
                start + index + len(literal),
                "JSON path was absent from the masked sample.",
                warning=True,
            )


def diagnose_sql(
    sql: str, fields: tuple[JsonField, ...] = (), *, memory_mb: int = DEFAULT_MEMORY
) -> tuple[SqlIssue, ...]:
    if not sql.strip():
        return ()
    if len(sql) > MAX_EDITOR_CHARS:
        return (SqlIssue(0, 0, "SQL is too long for inline checking.", warning=True),)
    issues = []
    deadline = monotonic() + CHECK_TIMEOUT
    with query_sandbox(memory_mb, bind_only=True) as db:
        timer = threading.Timer(CHECK_TIMEOUT, db.interrupt)
        timer.daemon = True
        timer.start()
        try:
            for count, (index, statement) in enumerate(islice(statements(sql), MAX_STATEMENTS + 1)):
                if count == MAX_STATEMENTS:
                    issues.append(
                        SqlIssue(
                            index,
                            index + len(statement),
                            "SQL check stopped after 32 statements.",
                            warning=True,
                        )
                    )
                    break
                if monotonic() >= deadline:
                    issues.append(
                        SqlIssue(
                            index, index + len(statement), "SQL check timed out.", warning=True
                        )
                    )
                    break
                prepared = False
                try:
                    parsed = db.extract_statements(statement)
                    if not parsed:
                        continue
                    if len(parsed) != 1 or parsed[0].type != duckdb.StatementType.SELECT:
                        issues.append(
                            SqlIssue(
                                index,
                                index + len(statement),
                                "The workbench checks SELECT statements only.",
                            )
                        )
                        continue
                    prepared = True
                    db.execute(_PREPARE + statement)
                    db.execute("DEALLOCATE burrow_sql_check")
                except duckdb.Error as error:
                    issues.append(_binding_issue(error, index, statement, prepared=prepared))
                else:
                    issues.extend(_path_warnings(statement, index, fields))
                if len(issues) >= MAX_STATEMENTS:
                    break
        finally:
            timer.cancel()
            timer.join()
    return tuple(issues[:MAX_STATEMENTS])
