"""Build and validate Data Platform Delivery Stream batches."""

from __future__ import annotations

import gzip
import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from burrow.core.models import Delivery
from burrow.publish.delivery_stream import SCHEMA_TYPES, VERSION, identify, parse_batch

FORMATS = (
    ("NextGen JSON", "data-log"),
    ("NextGen JSON (no Type)", "native"),
    ("HDS data · LSJ", "hds-lsj"),
    ("HDS data · JSON", "hds-json"),
    ("HDS schema · combined", "hds-schema"),
    ("HDS schema · active", "hds-schema-active"),
    ("HDS schema · cold", "hds-schema-cold"),
    ("Audit log · JSON", "audit-log"),
)
MAX_BODY = 8 * 1024 * 1024


def example_payload(kind: str) -> str:
    timestamp = datetime.now(UTC).isoformat()
    template = {"index_patterns": ["burrow-test-*"], "template": {"mappings": {"properties": {}}}}
    if kind == "hds-schema":
        return json.dumps({"active": template, "cold": template}, indent=2)
    if kind in SCHEMA_TYPES:
        return json.dumps(template, indent=2)
    if kind.startswith("hds-"):
        records = [
            {"DocumentId": str(uuid4()), "Timestamp": timestamp, "Data": {"Value": value}}
            for value in (42, 43)
        ]
        if kind == "hds-lsj":
            return "\n".join(json.dumps(row) for row in records)
    elif kind == "audit-log":
        records = [{"RecordId": str(uuid4()), "Timestamp": timestamp, "Action": "Example"}]
    else:
        records = [{"Timestamp": timestamp, "Value": value} for value in (42, 43)]
    return json.dumps(records, indent=2)


@dataclass(frozen=True)
class RunSize:
    count: int
    rate: float
    seconds: float

    def validate(self) -> None:
        if not 0 <= self.count <= 100_000 or not 0 <= self.seconds <= 3600:
            raise ValueError("Use up to 100,000 messages or a duration of up to 3,600 seconds.")
        if not self.count and not self.seconds:
            raise ValueError("Set a message limit, a duration, or both.")
        if not math.isfinite(self.rate) or not 0.01 <= self.rate <= 1000:
            raise ValueError("Set a rate from 0.01 to 1,000 messages per second.")


@dataclass(frozen=True)
class DeliveryPublish:
    exchange: str
    routing_key: str
    app_id: str
    source: str
    environment: str
    kind: str
    event: str = "create"
    compress: bool = False
    low_latency: bool = False
    legacy_header: bool = False
    correlation: str = ""

    def batches(self, text: str, batch_size: int) -> list[tuple[bytes, dict]]:
        if len(text.encode("utf-8")) > MAX_BODY:
            raise ValueError("Load up to 8 MiB of UTF-8 input.")
        if self.kind not in {kind for _, kind in FORMATS}:
            raise ValueError("Choose a Delivery Stream format.")
        parts = self.routing_key.split(".")
        if (
            len(parts) != 3
            or not all(re.fullmatch(r"[A-Za-z0-9_-]+", part) for part in parts[:2])
            or not VERSION.fullmatch(parts[-1])
            or any(
                len(value.encode()) > 255
                for value in (self.routing_key, self.exchange, self.app_id, self.correlation)
            )
        ):
            raise ValueError(
                "Use namespace.dataset.vMAJ[_MIN[_PATCH]] and AMQP fields up to 255 bytes."
            )
        if not self.source.strip() or not re.fullmatch(
            r"[^.\s]+(?:\.[^.\s]+)+|streams_classic", self.app_id
        ):
            raise ValueError(
                "Set the sending source and an App ID like app.namespace or streams_classic."
            )
        if self.environment not in {"dev", "test", "staging", "prod"}:
            raise ValueError("Choose a Delivery Stream environment.")
        if self.kind != "audit-log" and (self.event != "create" or self.correlation):
            raise ValueError("Only audit logs support update, delete and correlation IDs.")
        if self.kind == "audit-log" and (
            self.low_latency or self.event not in {"create", "update", "delete"}
        ):
            raise ValueError("Audit logs support create, update and delete without low latency.")
        if not 0 <= batch_size <= 100_000:
            raise ValueError("Use a batch size from 1 to 100,000, or blank for the entire input.")

        content_type = "application/lsj" if self.kind == "hds-lsj" else "application/json"
        kind = {"native": "", "hds-lsj": "hds-data", "hds-json": "hds-data"}.get(
            self.kind, self.kind
        )
        headers: dict = {
            "version" if self.legacy_header else "headerVersion": 1,
            "environment": self.environment,
            "source": self.source,
            "eventType": self.event,
        }
        if self.low_latency:
            headers["lowLatency"] = 1
        properties = {"app_id": self.app_id, "content_type": content_type, "headers": headers}
        if kind:
            properties["type"] = kind
        if kind == "audit-log":
            properties["correlation_id"] = self.correlation or str(uuid4())

        delivery = Delivery(
            "", self.exchange, self.routing_key, text.encode(), json.dumps(properties)
        )
        envelope = identify(delivery)
        if envelope is None:
            raise ValueError("The message does not identify a Delivery Stream envelope.")
        batch = parse_batch(delivery, envelope)
        warnings = (*envelope.warnings, *batch.warnings)
        if warnings:
            raise ValueError(" ".join(warnings))
        if kind in SCHEMA_TYPES:
            return [self.encode(text, properties)]

        groups = []
        step = batch_size or len(batch.records)
        for index in range(0, len(batch.records), step):
            records = batch.records[index : index + step]
            props = {**properties, "headers": dict(headers)}
            if kind in {"", "hds-data"}:
                props["headers"]["recordCount"] = len(records)
            if content_type == "application/lsj":
                payload = "\n".join(
                    json.dumps(row, ensure_ascii=False, allow_nan=False) for row in records
                )
            else:
                # Retain the caller's JSON envelope when no batching override is requested.
                payload = (
                    text
                    if not batch_size
                    else json.dumps(records, ensure_ascii=False, allow_nan=False)
                )
            groups.append(self.encode(payload, props))
        return groups

    def encode(self, text: str, props: dict) -> tuple[bytes, dict]:
        data = text.encode("utf-8")
        if self.compress:
            data = gzip.compress(data, mtime=0)
            props = {**props, "content_encoding": "gzip"}
        return data, props


def outgoing_properties(properties: dict) -> dict:
    result = {**properties, "timestamp": datetime.now(UTC)}
    if properties.get("type") == "audit-log":
        result["message_id"] = str(uuid4())
    return result
