"""Interpret the Data Platform envelope without changing RabbitMQ deliveries."""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from difflib import unified_diff
from pathlib import Path
from typing import TYPE_CHECKING, Any

from burrow.core.decoding import reject_constant

if TYPE_CHECKING:
    from collections.abc import Iterable

    from burrow.core.models import Delivery


PREFIXES = ("x.deliverystream.", "q.deliverystream.", "s.deliverystream.")
SCHEMA_TYPES = {"hds-schema", "hds-schema-active", "hds-schema-cold"}
MESSAGE_TYPES = SCHEMA_TYPES | {"hds-data", "data-log", "audit-log"}
VERSION = re.compile(r"v[0-9]+(?:_[0-9]+){0,2}", re.IGNORECASE)
PASCAL_CASE = re.compile(r"[A-Z][A-Za-z0-9]*")
FILTER = re.compile(
    r"(?:^|\s)(namespace|dataset|version|source|environment|type|producer|correlation|event)"
    r'=(?:"([^"]*)"|([^\s]+))(?=\s|$)',
    re.IGNORECASE,
)


def topology_dataset(name: str) -> tuple[str, str] | None:
    """Read the namespace and dataset from a Delivery Stream topology name.

    >>> topology_dataset("x.deliverystream.traffic.signs.v1")
    ('traffic', 'signs')
    >>> topology_dataset("amq.topic") is None
    True
    """
    if not name.startswith(PREFIXES):
        return None
    parts = name.split(".")[2:]
    if parts[0] == "auditlog" and len(parts) == 1:
        return "audit", "auditlog"
    if len(parts) >= 3 and VERSION.fullmatch(parts[-1]):
        parts.pop()
    if not parts or not parts[0]:
        return None
    return parts[0], ".".join(parts[1:])


def field(value: Any) -> str:
    return str(value) if isinstance(value, str | int) and not isinstance(value, bool) else ""


@dataclass(frozen=True)
class Envelope:
    namespace: str
    dataset: str
    version: str
    producer: str
    environment: str
    source: str
    kind: str
    event: str
    correlation: str
    message_id: str
    sent: str
    header_version: str
    content_type: str
    declared_count: int | None
    low_latency: bool
    warnings: tuple[str, ...]
    properties: dict

    @property
    def dataset_key(self) -> tuple[str, str]:
        return self.namespace, self.dataset

    @property
    def schema_key(self) -> tuple[str, ...]:
        return (*self.dataset_key, self.version, self.producer, self.source, self.environment)


@dataclass(frozen=True)
class Batch:
    records: tuple[Any, ...]
    templates: dict[str, Any]
    warnings: tuple[str, ...]


def identify(delivery: Delivery) -> Envelope | None:
    props = json.loads(delivery.properties)
    headers = {str(k).casefold(): v for k, v in (props.get("headers") or {}).items()}
    kind = field(props.get("type")).casefold()
    route = delivery.routing_key.split(".")
    named = topology_dataset(delivery.exchange)
    if (
        named is None
        and kind not in MESSAGE_TYPES
        and not (
            len(route) == 3 and headers.keys() & {"headerversion", "recordcount", "lowlatency"}
        )
    ):
        return None

    warnings = []
    namespace, dataset, version = (route + ["", "", ""])[:3]
    if len(route) != 3 or not namespace or not dataset or not VERSION.fullmatch(version):
        warnings.append("Routing key must be namespace.dataset.vMAJ[_MIN[_PATCH]].")
    if (
        named
        and named[0] != namespace
        and not (kind == "audit-log" and named == ("audit", "auditlog"))
    ):
        warnings.append("Routing namespace differs from the exchange namespace.")
    if kind and kind not in MESSAGE_TYPES:
        warnings.append(f"Unknown message type {kind}.")

    current = field(headers.get("headerversion"))
    legacy = field(headers.get("version"))
    if current and legacy and current != legacy:
        warnings.append("headerVersion and legacy version disagree.")
    header_version = current or legacy
    if header_version and header_version != "1":
        warnings.append(f"Unsupported header version {header_version}.")
    elif not header_version:
        warnings.append("No header version declared.")

    event = field(headers.get("eventtype")).casefold() or "create"
    if event not in ({"create", "update", "delete"} if kind == "audit-log" else {"create"}):
        warnings.append(f"Unexpected eventType {event} for this message type.")
    environment = field(headers.get("environment"))
    if environment and environment.casefold() not in {"dev", "test", "staging", "prod"}:
        warnings.append(f"Unknown environment {environment}.")
    raw_count = headers.get("recordcount")
    declared_count = raw_count if type(raw_count) is int and raw_count >= 0 else None
    if raw_count is not None and declared_count is None:
        warnings.append("recordCount must be a non-negative integer.")

    low_latency = headers.get("lowlatency")
    if low_latency is not None and (type(low_latency) is not int or low_latency != 1):
        warnings.append("lowLatency must be the integer 1 when present.")
    if kind == "audit-log" and (low_latency is not None or raw_count is not None):
        warnings.append("Audit batches do not define lowLatency or recordCount.")

    return Envelope(
        namespace,
        dataset,
        version,
        field(props.get("app_id")),
        environment,
        field(headers.get("source")),
        kind or "data-log",
        event,
        field(props.get("correlation_id")),
        field(props.get("message_id")),
        field(props.get("timestamp")),
        header_version,
        field(props.get("content_type")).partition(";")[0].strip().casefold(),
        declared_count,
        type(low_latency) is int and low_latency == 1,
        tuple(warnings),
        props,
    )


def parse_batch(delivery: Delivery, envelope: Envelope) -> Batch:
    decoded = delivery.decoded
    if decoded.error:
        return Batch((), {}, (decoded.error,))
    try:
        text = decoded.data.decode("utf-8-sig")
    except UnicodeError:
        return Batch((), {}, ("Payload is not UTF-8.",))

    warnings = []
    records: list[Any] = []
    templates: dict[str, Any] = {}
    value: Any = None
    if envelope.content_type != "application/lsj":
        try:
            value = json.loads(text, parse_constant=reject_constant)
        except ValueError, RecursionError:
            if envelope.kind != "hds-data":
                return Batch((), {}, ("Payload is not valid JSON.",))
            warnings.append("Payload did not parse as JSON. Trying line-separated HDS data.")
    if envelope.content_type == "application/lsj" or (
        value is None and envelope.kind == "hds-data"
    ):
        if envelope.kind != "hds-data":
            warnings.append("application/lsj is documented for HDS data.")
        for number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line, parse_constant=reject_constant))
            except ValueError, RecursionError:
                if len(warnings) < 10:
                    warnings.append(f"Line {number} is not valid JSON.")
    elif envelope.kind in SCHEMA_TYPES:
        if isinstance(value, dict):
            if envelope.kind == "hds-schema":
                templates = {side: value[side] for side in ("active", "cold") if side in value}
                if any(not isinstance(templates.get(side), dict) for side in ("active", "cold")):
                    warnings.append("Combined HDS schema should contain active and cold templates.")
            else:
                side = envelope.kind.rsplit("-", 1)[-1]
                templates = {side: value.get(side, value)}
                if not isinstance(templates[side], dict):
                    warnings.append(f"The {side} template should be a JSON object.")
        else:
            warnings.append("HDS schema should be a JSON object.")
    elif isinstance(value, list):
        records = value
    elif isinstance(value, dict):
        wrapped = value.get("Records")
        records = wrapped if len(value) == 1 and isinstance(wrapped, list) else [value]
    else:
        warnings.append("Expected a JSON record or an array of records.")

    if envelope.content_type not in {"application/json", "application/lsj"}:
        warnings.append("Expected a Delivery Stream content type.")
    if envelope.kind not in SCHEMA_TYPES:
        if not records:
            warnings.append("Batch contains no readable records.")
        if envelope.declared_count is not None and envelope.declared_count != len(records):
            warnings.append(
                f"recordCount declares {envelope.declared_count}, parsed {len(records)}."
            )
        if any(not isinstance(record, dict) for record in records):
            warnings.append("Batch contains a record that is not a JSON object.")
        if envelope.kind == "hds-data" and any(
            not isinstance(record, dict) or not {"DocumentId", "Timestamp", "Data"} <= record.keys()
            for record in records
        ):
            warnings.append("Expected DocumentId, Timestamp and Data in each HDS record.")
        invalid_key = first_invalid_key(records)
        if invalid_key is not None:
            warnings.append(f"JSON key {invalid_key!r} should use PascalCase.")
    return Batch(tuple(records), templates, tuple(warnings))


def first_invalid_key(records: list[Any]) -> str | None:
    pending: list[Any] = [iter(records)]
    while pending:
        for value in pending[-1]:
            if isinstance(value, dict):
                invalid = next((key for key in value if not PASCAL_CASE.fullmatch(key)), None)
                if invalid is not None:
                    return invalid
                pending.append(iter(value.values()))
                break
            if isinstance(value, list):
                pending.append(iter(value))
                break
        else:
            pending.pop()
    return None


def parse_filter(query: str) -> tuple[str, tuple[tuple[str, str], ...]]:
    fields = tuple(
        (
            "kind" if key.casefold() == "type" else key.casefold(),
            (quoted or unquoted or "").casefold(),
        )
        for key, quoted, unquoted in FILTER.findall(query)
    )
    return FILTER.sub(" ", query).strip(), fields


def match_fields(delivery: Delivery, fields: tuple[tuple[str, str], ...]) -> bool:
    if not fields:
        return True
    envelope = delivery.envelope
    return envelope is not None and all(
        getattr(envelope, key).casefold() == value for key, value in fields
    )


def related_delivery(delivery: Delivery, selected: Envelope) -> bool:
    envelope = delivery.envelope
    if envelope is None:
        return False
    if selected.kind == "audit-log":
        return bool(selected.correlation) and (
            envelope.kind == "audit-log" and envelope.correlation == selected.correlation
        )
    if envelope.kind not in SCHEMA_TYPES:
        return False
    if selected.kind in SCHEMA_TYPES:
        return (
            envelope.dataset_key == selected.dataset_key
            and envelope.schema_key[3:] == selected.schema_key[3:]
        )
    return envelope.schema_key == selected.schema_key


def template_diff(previous: Any, current: Any, side: str) -> str:
    def lines(value: Any) -> list[str]:
        return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True).splitlines()

    return "\n".join(
        unified_diff(
            lines(previous),
            lines(current),
            fromfile=f"previous {side}",
            tofile=f"current {side}",
            lineterm="",
        )
    )


def export_records(path: Path, deliveries: Iterable[Delivery], index: int | None = None) -> int:
    """Write decoded records atomically without replacing existing exports."""
    count = 0
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".delivery-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            for delivery in deliveries:
                envelope, batch = delivery.envelope, delivery.batch
                if envelope is None or batch is None:
                    continue
                records = (
                    enumerate(batch.records, 1)
                    if index is None
                    else ((index + 1, record) for record in batch.records[index : index + 1])
                )
                for position, record in records:
                    output.write(
                        json.dumps(
                            {
                                "received": delivery.received,
                                "exchange": delivery.exchange,
                                "routing_key": delivery.routing_key,
                                "properties": envelope.properties,
                                "record_index": position,
                                "record": record,
                            },
                            ensure_ascii=True,
                            allow_nan=False,
                        )
                        + "\n"
                    )
                    count += 1
        if count:
            # The app generates an unused filename for each export.
            os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    return count
