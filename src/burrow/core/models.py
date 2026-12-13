from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from hashlib import sha256

from burrow.core.decoding import Decoded, decode
from burrow.publish.delivery_stream import Batch, Envelope, identify, parse_batch


def capture_time() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def terminal_text(value: str, *, multiline: bool = False) -> str:
    allowed = "\n\t" if multiline else ""
    return "".join(
        char
        if char in allowed or unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
        else f"\\x{ord(char):02x}"
        for char in value
    )


@dataclass(frozen=True)
class Source:
    kind: str
    name: str
    exchange_type: str = ""
    routing_key: str = ""
    offset: str | int | datetime = "next"
    ready: int | None = None
    consumers: int | None = None

    @property
    def label(self) -> str:
        name = self.name or "(default)"
        route = f" · {self.routing_key}" if self.kind == "Exchange" and self.routing_key else ""
        return f"{self.kind} / {name}{route}"

    @property
    def identity(self) -> str:
        return json.dumps([self.kind, self.name, self.routing_key], ensure_ascii=False)


def source_scope(broker: str, source: Source) -> str:
    return sha256(f"{broker}\n{source.identity}".encode()).hexdigest()


@dataclass(frozen=True)
class Delivery:
    received: str
    exchange: str
    routing_key: str
    body: bytes
    properties: str

    @cached_property
    def envelope(self) -> Envelope | None:
        return identify(self)

    @cached_property
    def batch(self) -> Batch | None:
        return parse_batch(self, self.envelope) if self.envelope is not None else None

    @cached_property
    def batch_counts(self) -> tuple[int, bool] | None:
        if self.envelope is None:
            return None
        batch = parse_batch(self, self.envelope)
        return len(batch.records), bool(self.envelope.warnings or batch.warnings)

    @cached_property
    def metadata(self) -> dict:
        return json.loads(self.properties)

    @cached_property
    def json_body(self):
        try:
            return json.loads(self.content)
        except ValueError, RecursionError:
            return None

    @cached_property
    def decoded(self) -> Decoded:
        return decode(self.body, self.metadata)

    @cached_property
    def content(self) -> str:
        return self.decoded.data.decode("utf-8", errors="replace")

    @property
    def formatted_body(self) -> str:
        return self.format_body(self.decoded.data)

    @staticmethod
    def format_body(data: bytes) -> str:
        try:
            decoded = data.decode("utf-8")
        except UnicodeDecodeError:
            return "\n".join(
                f"{offset:08x}  {data[offset : offset + 16].hex(' ')}"
                for offset in range(0, len(data), 16)
            )
        try:
            return json.dumps(json.loads(decoded), indent=2, ensure_ascii=True)
        except ValueError, RecursionError:
            return terminal_text(decoded, multiline=True)
