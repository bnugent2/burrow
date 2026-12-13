"""Local drafts and a versioned interchange format without connection profiles."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from uuid import uuid4

from burrow.core.config import write_private
from burrow.core.masking import MASK_HEADER, declared_masks

MAX_COLLECTION_BYTES = 32 * 1024 * 1024
DELIVERY_INPUTS = ("app", "source", "correlation", "batch", "count", "rate", "seconds")
DELIVERY_SELECTS = ("format", "env", "event")
DELIVERY_SWITCHES = ("gzip", "latency", "legacy")
OPTIONS = {
    "amqp": {"format", "properties"},
    "delivery": set(DELIVERY_INPUTS + DELIVERY_SELECTS + DELIVERY_SWITCHES),
}


@dataclass(frozen=True)
class MessageDraft:
    kind: str
    exchange: str
    routing_key: str
    body: str
    options: dict[str, str | bool] = field(default_factory=dict)
    title: str = ""
    group: str = ""
    description: str = ""
    key: str = field(default_factory=lambda: uuid4().hex)

    templated: bool = False
    masks: list[str] = field(default_factory=list)
    shared_catalog: str = ""
    shared_key: str = ""

    def with_masks(self, properties: dict) -> dict:
        if not self.masks:
            return properties
        headers = properties.get("headers") or {}
        paths = [rule.path for rule in declared_masks(headers)]
        headers = {key: value for key, value in headers.items() if key.casefold() != MASK_HEADER}
        combined = headers | {MASK_HEADER: list(dict.fromkeys(paths + self.masks))}
        declared_masks(combined)
        return {**properties, "headers": combined}

    def validate(self) -> None:
        texts = (
            self.exchange,
            self.routing_key,
            self.body,
            self.title,
            self.group,
            self.description,
            self.key,
            self.shared_catalog,
            self.shared_key,
        )
        if (
            not isinstance(self.kind, str)
            or self.kind not in OPTIONS
            or not isinstance(self.templated, bool)
            or any(not isinstance(value, str) for value in texts)
        ):
            raise ValueError("A saved message has an invalid type or field.")
        if not isinstance(self.masks, list):
            raise ValueError("Use a list of JSON Pointer masks.")
        declared_masks({MASK_HEADER: self.masks})
        if not self.title.strip() or len(self.title) > 120 or len(self.group) > 120:
            raise ValueError("Enter a title and keep titles and groups within 120 characters.")
        if len(self.description) > 4000 or not self.key:
            raise ValueError("A saved message has an invalid identifier or description.")
        if not isinstance(self.options, dict) or self.options.keys() - OPTIONS[self.kind]:
            raise ValueError("A saved message contains unsupported options.")
        for key, value in self.options.items():
            expected = bool if key in DELIVERY_SWITCHES else str
            if not isinstance(value, expected):
                raise ValueError("A saved message has an invalid option value.")
        if self.kind == "amqp" and self.options.get("format", "json") not in (
            "json",
            "text",
            "base64",
        ):
            raise ValueError("Choose a supported AMQP body format.")
        if self.kind == "delivery":
            from burrow.publish.delivery import FORMATS

            if self.options.get("format", "data-log") not in {value for _, value in FORMATS}:
                raise ValueError("Choose a supported Delivery Stream format.")
            if self.options.get("env", "dev") not in ("dev", "test", "staging", "prod"):
                raise ValueError("Choose a supported Delivery Stream environment.")
            if self.options.get("event", "create") not in ("create", "update", "delete"):
                raise ValueError("Choose a supported audit event.")


class Catalog:
    def __init__(self, path: Path) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        db = sqlite3.connect(self.path)
        try:
            db.execute(
                "CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY, content TEXT NOT NULL)"
            )
        except sqlite3.Error:
            db.close()
            raise
        return db

    def entries(self) -> list[MessageDraft]:
        if not self.path.exists():
            return []
        with closing(self.connect()) as db:
            messages = [
                MessageDraft(**json.loads(content))
                for (content,) in db.execute("SELECT content FROM drafts")
            ]
        return sorted(
            messages, key=lambda draft: (draft.group.casefold(), draft.title.casefold(), draft.key)
        )

    def save(self, draft: MessageDraft) -> None:
        self.save_many([draft])

    def save_many(self, drafts: list[MessageDraft]) -> None:
        for draft in drafts:
            draft.validate()
        with closing(self.connect()) as db, db:
            db.executemany(
                "INSERT INTO drafts (id, content) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET content = excluded.content",
                [(draft.key, json.dumps(asdict(draft), ensure_ascii=False)) for draft in drafts],
            )

    def delete(self, key: str) -> None:
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM drafts WHERE id = ?", (key,))

    def import_file(self, path: Path) -> int:
        try:
            with path.open("rb") as source:
                raw = source.read(MAX_COLLECTION_BYTES + 1)
            if len(raw) > MAX_COLLECTION_BYTES:
                raise ValueError("The collection exceeds 32 MiB.")
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("version") not in (1, 2):
                raise ValueError("Choose a Burrow message collection (version 1 or 2).")
            items = data.get("messages")
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise ValueError("The collection must contain a list of messages.")
            for item in items:
                item.pop("shared_catalog", None)
                item.pop("shared_key", None)
                if data["version"] == 1:
                    item.pop("templated", None)
                    item.pop("masks", None)
            drafts = [replace(MessageDraft(**item), key=uuid4().hex) for item in items]
        except (TypeError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError("The collection contains invalid JSON or fields.") from exc
        self.save_many(drafts)
        return len(drafts)

    def export_file(self, path: Path, group: str | None = None) -> int:
        drafts = [draft for draft in self.entries() if group is None or draft.group == group]
        version = 2 if any(draft.templated or draft.masks for draft in drafts) else 1
        messages = [asdict(draft) for draft in drafts]
        for message in messages:
            message.pop("shared_catalog")
            message.pop("shared_key")
            if not message["masks"]:
                del message["masks"]
            if version == 1:
                del message["templated"]
        data = {"version": version, "messages": messages}
        if (
            len(json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")) + 1
            > MAX_COLLECTION_BYTES
        ):
            raise ValueError("This collection exceeds 32 MiB. Export a smaller group.")
        write_private(path, data, exclusive=True)
        return len(drafts)
