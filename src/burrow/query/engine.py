"""Query the masked projection of a capture with an isolated DuckDB connection."""

from __future__ import annotations

import json
import threading
from collections import deque
from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from itertools import batched
from time import monotonic
from typing import Any
from urllib.parse import unquote, urlsplit

import duckdb

from burrow.core.decoding import decode
from burrow.core.history import History
from burrow.core.masking import MaskRule, declared_masks, mask_fields, mask_json
from burrow.core.models import Delivery, Source

SCHEMA = (
    ("message_id", "BIGINT"),
    ("timestamp", "TIMESTAMPTZ"),
    ("source", "VARCHAR"),
    ("vhost", "VARCHAR"),
    ("exchange", "VARCHAR"),
    ("routing_key", "VARCHAR"),
    ("stream_offset", "BIGINT"),
    ("redelivered", "BOOLEAN"),
    ("properties", "JSON"),
    ("headers", "JSON"),
    ("payload_size", "BIGINT"),
    ("decoded_text", "VARCHAR"),
    ("payload_json", "JSON"),
    ("decode_status", "VARCHAR"),
)
DEFAULT_SQL = "SELECT * FROM messages ORDER BY message_id DESC"
DEFAULT_ROWS = 10_000
DEFAULT_TIMEOUT = 30
DEFAULT_MEMORY = 512
GRID_BYTES = 16 * 1024 * 1024


class QueryError(ValueError):
    pass


@dataclass(frozen=True)
class QueryMessage:
    key: int
    source: Source
    vhost: str | None
    delivery: Delivery


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    types: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]
    truncated: bool
    schema: tuple[str, ...] = ()


@dataclass(frozen=True)
class ResultLayout:
    columns: tuple[int, ...] = ()
    sort: int = 0
    descending: bool = False
    filter_column: int = 0
    contains: str = ""


class StreamBuffer:
    def __init__(self, max_rows: int, max_bytes: int) -> None:
        self.max_rows = max_rows
        self.max_bytes = max_bytes
        self.entries: deque[tuple[int, QueryMessage]] = deque()
        self.size = 0
        self.received = 0
        self.dropped = 0

    def append(self, source: Source, vhost: str, delivery: Delivery) -> None:
        self.received += 1
        size = (
            len(delivery.body)
            + len(delivery.properties.encode("utf-8"))
            + len(delivery.routing_key.encode("utf-8"))
            + len(delivery.exchange.encode("utf-8"))
            + 256
        )
        if size > self.max_bytes:
            self.dropped += 1
            return
        self.entries.append((size, QueryMessage(self.received, source, vhost, delivery)))
        self.size += size
        while len(self.entries) > self.max_rows or self.size > self.max_bytes:
            removed, _ = self.entries.popleft()
            self.dropped += 1
            self.size -= removed

    def snapshot(self) -> tuple[QueryMessage, ...]:
        return tuple(message for _, message in self.entries)


def saved_messages(
    history: History, session: int, through: int | None = None, *, after: int = 0
) -> Generator[QueryMessage]:
    with closing(history.query_deliveries(session, through=through, after=after)) as deliveries:
        for key, broker, identity, delivery in deliveries:
            kind, name, routing_key = json.loads(identity)
            vhost = None
            if broker.startswith(("amqp://", "amqps://")):
                vhost = unquote(urlsplit(broker).path[1:]) or "/"
            elif broker.startswith('["kubernetes",'):
                vhost = json.loads(broker)[-1]
            yield QueryMessage(key, Source(kind, name, routing_key=routing_key), vhost, delivery)


def saved_message(
    history: History, session: int, key: int, through: int | None = None
) -> QueryMessage | None:
    if not 1 <= key <= 2**63 - 1 or (through is not None and key > through):
        return None
    with closing(saved_messages(history, session, key, after=key - 1)) as messages:
        return next(messages, None)


def project(
    message: QueryMessage,
    rules: tuple[MaskRule, ...] = (),
    *,
    use_declarations: bool = True,
    include_opaque: bool = False,
) -> dict[str, Any]:
    delivery = message.delivery
    try:
        properties = json.loads(delivery.properties)
    except ValueError, RecursionError:
        properties = {}
    if not isinstance(properties, dict):
        properties = {}
    headers = properties.pop("headers", None) or {}
    if not isinstance(headers, dict):
        headers = {}
    redelivered = properties.get("redelivered")
    offset = headers.get("x-stream-offset") if message.source.kind == "Stream" else None
    if type(offset) is not int or not 0 <= offset < 2**63:
        offset = None
    invalid_declaration = False
    if use_declarations:
        try:
            rules = (*rules, *declared_masks(headers))
        except ValueError:
            invalid_declaration = True
    column_rules = {r.path.casefold() for r in rules if r.target == "column"}
    hidden_body = invalid_declaration or bool(column_rules & {"payload_json", "decoded_text"})
    body_rules = tuple(r for r in rules if r.target == "json")
    try:
        decoded = decode(delivery.body, {**properties, "headers": headers})
        status, payload = decoded.export()
    except ValueError, AttributeError, TypeError, RecursionError:
        status, payload = "base64", None
    text = None
    json_text = None
    if not hidden_body:
        if status == "json":
            payload = mask_json(payload, body_rules)
            json_text = json.dumps(payload, ensure_ascii=True)
            text = json_text if body_rules else decoded.data.decode("utf-8")
        elif status == "text" and not body_rules:
            text = payload

    header_rules = tuple(r for r in rules if r.target == "header")
    property_rules = tuple(r for r in rules if r.target == "property")
    mask_fields(headers, header_rules)
    mask_fields(properties, property_rules)
    if "redelivered" in column_rules or any(
        r.path.casefold() == "redelivered" for r in property_rules
    ):
        redelivered = None
        properties.pop("redelivered", None)
    if "stream_offset" in column_rules or any(
        r.path.casefold() == "x-stream-offset" for r in header_rules
    ):
        offset = None
        if "stream_offset" in column_rules:
            headers.pop("x-stream-offset", None)
    if any(r.path.casefold() == "headers" for r in property_rules):
        column_rules.add("headers")
    if "headers" in column_rules:
        offset = None
    if "properties" in column_rules:
        redelivered = None
    if use_declarations:
        headers = {key: val for key, val in headers.items() if key.casefold() != "x-burrow-mask"}
    row = dict(
        message_id=message.key,
        timestamp=delivery.received,
        source=message.source.label,
        vhost=message.vhost,
        exchange=delivery.exchange,
        routing_key=delivery.routing_key,
        stream_offset=offset,
        redelivered=redelivered,
        properties=json.dumps(properties, ensure_ascii=True),
        headers=json.dumps(headers, ensure_ascii=True),
        payload_size=len(delivery.body),
        decoded_text=text,
        payload_json=json_text,
        decode_status={"base64": "undecodable"}.get(status, status),
    )
    for column in column_rules.intersection(row):
        row[column] = None
    if include_opaque and status == "base64" and not hidden_body and not body_rules:
        row["payload_bytes"] = delivery.body
    return row


@contextmanager
def query_sandbox(
    memory_mb: int, *, bind_only: bool = False
) -> Generator[duckdb.DuckDBPyConnection]:
    with duckdb.connect(
        config={
            "enable_external_access": "false",
            "autoload_known_extensions": "false",
            "autoinstall_known_extensions": "false",
            "allow_community_extensions": "false",
            "python_enable_replacements": "false",
            "memory_limit": f"{memory_mb}MB",
            "threads": "1",
            "temp_directory": "",
        }
    ) as db:
        if bind_only:
            db.execute("PRAGMA disable_optimizer")
        db.execute("SET lock_configuration = true")
        columns = ", ".join(f'"{name}" {kind}' for name, kind in SCHEMA)
        db.execute(f"CREATE TABLE query_messages ({columns})")
        db.execute("CREATE VIEW messages AS SELECT * FROM query_messages")
        yield db


@contextmanager
def query_rows(
    messages: Iterable[QueryMessage],
    sql: str,
    rules: tuple[MaskRule, ...] = (),
    *,
    parameters: tuple[str | int, ...] = (),
    masking: bool = True,
    declarations: bool = True,
    max_rows: int | None = None,
    layout: ResultLayout = ResultLayout(),
    timeout: float = DEFAULT_TIMEOUT,
    memory_mb: int = DEFAULT_MEMORY,
    cancelled: threading.Event | None = None,
) -> Generator[
    tuple[
        tuple[str, ...],
        tuple[str, ...],
        Iterator[tuple[Any, ...]],
        Callable[[], None],
        tuple[str, ...],
    ]
]:
    for rule in rules:
        rule.validate()
    deadline = monotonic() + timeout
    stop = threading.Event()
    cancel = cancelled or threading.Event()

    def check() -> None:
        if cancel.is_set():
            raise QueryError("Query cancelled.")
        if monotonic() >= deadline:
            raise QueryError("Query timed out.")

    with query_sandbox(memory_mb) as db:

        def interrupt() -> None:
            while not stop.wait(0.05):
                if cancel.is_set() or monotonic() >= deadline:
                    db.interrupt()

        watcher = threading.Thread(target=interrupt, daemon=True)
        watcher.start()
        try:
            statements = db.extract_statements(sql)
            if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
                raise QueryError("Enter a single SELECT query.")
            loaders = ", ".join(f"unnest(?::{kind}[])" for _, kind in SCHEMA)
            source = iter(messages)
            try:
                for batch in batched(source, 32, strict=False):
                    check()
                    rows = [
                        project(
                            message,
                            rules if masking else (),
                            use_declarations=masking and declarations,
                        )
                        for message in batch
                    ]
                    db.execute(
                        f"INSERT INTO query_messages SELECT {loaders}",
                        [[row[name] for row in rows] for name, _ in SCHEMA],
                    )
            finally:
                if isinstance(source, Generator):
                    source.close()
            check()
            parsed = statements[0].query
            # Token positions are UTF-8 byte offsets. Remove a trailing statement terminator.
            raw = parsed.encode("utf-8")
            end = next(
                (
                    index
                    for index, token in duckdb.tokenize(parsed)
                    if token == duckdb.token_type.operator and raw[index : index + 1] == b";"
                ),
                len(raw),
            )
            parsed = raw[:end].decode("utf-8")

            relation = db.sql(parsed, params=parameters or None)
            if relation is None:
                raise QueryError("Enter a single SELECT query.")
            names = tuple(relation.columns)
            types = tuple(str(kind) for kind in relation.types)
            visible = layout.columns or tuple(range(1, len(names) + 1))
            requested = (*visible, layout.sort, layout.filter_column)
            if any(index < 0 or index > len(names) for index in requested) or 0 in visible:
                raise QueryError("A layout column is missing from this result.")
            aliases = ", ".join(f"c{index}" for index in range(1, len(names) + 1))
            projection = ", ".join(f"c{index}" for index in visible)
            sql = f"WITH result({aliases}) AS (\n{parsed}\n) SELECT {projection} FROM result"  # noqa: S608 - parsed SELECT, generated column ordinals
            params = list(parameters)
            if layout.filter_column and layout.contains:
                sql += f" WHERE contains(lower(CAST(c{layout.filter_column} AS VARCHAR)), lower(?))"
                params.append(layout.contains)
            if layout.sort:
                direction = "DESC" if layout.descending else "ASC"
                sql += f" ORDER BY c{layout.sort} {direction} NULLS LAST"
            if max_rows is not None:
                sql += f" LIMIT {max_rows + 1}"
            result = db.execute(sql, params)

            def rows() -> Iterator[tuple[Any, ...]]:
                while batch := result.fetchmany(128):
                    check()
                    yield from batch

            yield (
                tuple(names[index - 1] for index in visible),
                tuple(types[index - 1] for index in visible),
                rows(),
                check,
                names,
            )
        except duckdb.Error as error:
            check()
            raise QueryError(str(error).split("\n\n", 1)[0][:400]) from None
        except LookupError as error:
            raise QueryError(str(error)) from None
        finally:
            stop.set()
            watcher.join()


def run_query(
    messages: Iterable[QueryMessage],
    sql: str,
    rules: tuple[MaskRule, ...] = (),
    *,
    parameters: tuple[str | int, ...] = (),
    max_rows: int = DEFAULT_ROWS,
    layout: ResultLayout = ResultLayout(),
    masking: bool = True,
    declarations: bool = True,
    timeout: float = DEFAULT_TIMEOUT,
    memory_mb: int = DEFAULT_MEMORY,
    cancelled: threading.Event | None = None,
) -> QueryResult:
    with query_rows(
        messages,
        sql,
        rules,
        parameters=parameters,
        max_rows=max_rows,
        layout=layout,
        masking=masking,
        declarations=declarations,
        timeout=timeout,
        memory_mb=memory_mb,
        cancelled=cancelled,
    ) as (names, types, rows, _, schema):
        rows_out = []
        size = 0
        for row in rows:
            size += sum(
                len(str(value).encode("utf-8")) if value is not None else 1 for value in row
            )
            if len(rows_out) == max_rows or size > GRID_BYTES:
                return QueryResult(names, types, tuple(rows_out), True, schema)
            rows_out.append(row)
        return QueryResult(names, types, tuple(rows_out), False, schema)
