from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from burrow.core.models import Delivery, Source, capture_time
from burrow.core.payloads import match_payload, payload_filter
from burrow.publish.delivery_stream import Envelope, match_fields, parse_filter, related_delivery

WINDOW = 500

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    broker TEXT NOT NULL,
    source TEXT NOT NULL,
    label TEXT NOT NULL,
    started TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    received TEXT NOT NULL,
    exchange TEXT NOT NULL,
    routing_key TEXT NOT NULL,
    body BLOB NOT NULL,
    properties TEXT NOT NULL,
    content TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, id);
CREATE INDEX IF NOT EXISTS sessions_source ON sessions(broker, source, id);
CREATE VIRTUAL TABLE IF NOT EXISTS message_search USING fts5(content);
CREATE TRIGGER IF NOT EXISTS index_message AFTER INSERT ON messages BEGIN
    INSERT INTO message_search(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS unindex_message AFTER DELETE ON messages BEGIN
    DELETE FROM message_search WHERE rowid = old.id;
END;
"""


@dataclass(frozen=True)
class Session:
    key: int
    broker: str
    label: str
    started: str
    count: int


class History:
    def __init__(self, path: Path, *, read_only: bool = False) -> None:
        self.path = path
        self.read_only = read_only

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection]:
        database = f"{self.path.resolve().as_uri()}?mode=ro" if self.read_only else self.path
        with closing(sqlite3.connect(database, uri=self.read_only)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)

    def start(self, broker: str, source: Source) -> int:
        with self.connect() as db:
            row = db.execute(
                "INSERT INTO sessions(broker, source, label, started) VALUES (?, ?, ?, ?)",
                (broker, source.identity, source.label, capture_time()),
            )
            assert row.lastrowid is not None  # noqa: S101 - SQLite INSERT invariant
            return row.lastrowid

    def append(self, session: int, delivery: Delivery) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO messages
                   (session_id, received, exchange, routing_key, body, properties, content)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    session,
                    delivery.received,
                    delivery.exchange,
                    delivery.routing_key,
                    delivery.body,
                    delivery.properties,
                    delivery.content.replace("\x00", " "),
                ),
            )

    def sessions(self, *, limit: int = -1, offset: int = 0) -> list[Session]:
        with self.connect() as db:
            return [
                Session(*row)
                for row in db.execute(
                    """SELECT s.id, s.broker, s.label, s.started,
                              (SELECT count(*) FROM messages WHERE session_id = s.id)
                       FROM sessions s ORDER BY s.id DESC LIMIT ? OFFSET ?""",
                    (limit, offset),
                )
            ]

    def query_watermark(self, session: int) -> int:
        with self.connect() as db:
            return db.execute(
                "SELECT coalesce(max(id), 0) FROM messages WHERE session_id = ?", (session,)
            ).fetchone()[0]

    def query_deliveries(
        self, session: int, *, through: int | None = None, after: int = 0
    ) -> Generator[tuple[int, str, str, Delivery]]:
        with self.connect() as db:
            db.execute("BEGIN")
            if not db.execute("SELECT 1 FROM sessions WHERE id = ?", (session,)).fetchone():
                raise LookupError("This saved session has been deleted.")
            rows = db.execute(
                """SELECT m.id, s.broker, s.source, m.received, m.exchange, m.routing_key,
                          m.body, m.properties
                   FROM messages m JOIN sessions s ON s.id = m.session_id
                   WHERE s.id = ? AND m.id > ? AND m.id <= ? ORDER BY m.id""",
                (session, after, through if through is not None else 2**63 - 1),
            )
            for key, broker, source, *fields in rows:
                yield key, broker, source, Delivery(*fields)

    def latest_source(self, broker: str) -> Source | None:
        with self.connect() as db:
            row = db.execute(
                """SELECT s.source FROM sessions s WHERE s.broker = ?
                   AND EXISTS (SELECT 1 FROM messages WHERE session_id = s.id)
                   ORDER BY s.id DESC LIMIT 1""",
                (broker,),
            ).fetchone()
        if row is None:
            return None
        kind, name, routing_key = json.loads(row[0])
        return Source(kind, name, routing_key=routing_key)

    def previous(self, broker: str, source: Source) -> list[Delivery]:
        with self.connect() as db:
            rows = db.execute(
                """SELECT received, exchange, routing_key, body, properties
                   FROM messages JOIN sessions ON sessions.id = messages.session_id
                   WHERE broker = ? AND source = ?
                   ORDER BY messages.id DESC LIMIT ?""",
                (broker, source.identity, WINDOW),
            )
            return [Delivery(*row) for row in reversed(rows.fetchall())]

    def page(self, session: int, *, after: int = 0, query: str = "") -> list[tuple[int, Delivery]]:
        text, fields = parse_filter(query)
        text, payload_fields = payload_filter(text)
        params: list[int | str] = [session, after]
        where = ""
        if text:
            terms = re.findall(r"[^\W_]+", text, flags=re.UNICODE)
            if not terms:
                return []
            params.append(" AND ".join(f'"{term}"' for term in terms))
            where = "AND id IN (SELECT rowid FROM message_search WHERE message_search MATCH ?)"
        with self.connect() as db:
            if fields:
                db.create_function(
                    "delivery_matches",
                    3,
                    lambda exchange, routing, properties: match_fields(
                        Delivery("", exchange, routing, b"", properties), fields
                    ),
                    deterministic=True,
                )
                where += " AND delivery_matches(exchange, routing_key, properties)"
            if payload_fields:
                db.create_function(
                    "payload_matches",
                    2,
                    lambda body, props: match_payload(
                        Delivery("", "", "", body, props), payload_fields
                    ),
                    deterministic=True,
                )
                where += " AND payload_matches(body, properties)"
            # where contains fixed fragments only. Search values are bound separately.
            rows = db.execute(
                f"""SELECT id, received, exchange, routing_key, body, properties
                    FROM messages WHERE session_id = ? AND id > ? {where}
                    ORDER BY id LIMIT ?""",  # noqa: S608 - fixed SQL fragments and bound parameters
                [*params, WINDOW + 1],
            )
            return [(row[0], Delivery(*row[1:])) for row in rows]

    def delivery_context(self, session: int, message: int, envelope: Envelope) -> list[Delivery]:
        audit = envelope.kind == "audit-log"
        with self.connect() as db:
            db.create_function(
                "related_delivery",
                3,
                lambda exchange, routing, properties: related_delivery(
                    Delivery("", exchange, routing, b"", properties), envelope
                ),
                deterministic=True,
            )
            if audit:
                rows = db.execute(
                    """SELECT received, exchange, routing_key, body, properties
                       FROM messages WHERE session_id = ?
                       AND related_delivery(exchange, routing_key, properties)
                       ORDER BY id LIMIT ?""",
                    (session, WINDOW),
                )
                return [Delivery(*row) for row in rows]
            rows = db.execute(
                """SELECT received, exchange, routing_key, body, properties
                   FROM messages WHERE session_id = ? AND id < ?
                   AND related_delivery(exchange, routing_key, properties)
                   ORDER BY id DESC LIMIT ?""",
                (session, message, WINDOW),
            )
            return [Delivery(*row) for row in reversed(rows.fetchall())]

    def delete(self, session: int) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM sessions WHERE id = ?", (session,))

    def delete_all(self, *, through: int) -> int:
        with self.connect() as db:
            return db.execute("DELETE FROM sessions WHERE id <= ?", (through,)).rowcount
