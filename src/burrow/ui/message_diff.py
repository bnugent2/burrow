"""Compare message fields after applying the shared masked projection."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from burrow.core.masking import MaskRule, declared_masks
from burrow.query.engine import QueryMessage, project

DEFAULT_IGNORED = (
    "/metadata/timestamp",
    "/metadata/message_id",
    "/properties/timestamp",
    "/properties/message_id",
)
MAX_DIFF_BYTES = 8 * 1024 * 1024
MISSING = object()


@dataclass(frozen=True)
class MessageDiff:
    mode: str
    changes: tuple[dict[str, Any], ...]
    truncated: bool


def message_diff(
    baseline: QueryMessage,
    selected: QueryMessage,
    rules: tuple[MaskRule, ...] = (),
    ignored: tuple[str, ...] = DEFAULT_IGNORED,
) -> MessageDiff:
    if len(ignored) > 64 or any(not path.startswith("/") or len(path) > 1024 for path in ignored):
        raise ValueError("Use up to 64 ignored JSON Pointer paths, such as /payload/updatedAt.")
    messages = (baseline, selected)
    for message in messages:
        delivery = message.delivery
        if len(delivery.body) + len(delivery.properties) > MAX_DIFF_BYTES:
            raise ValueError("Choose messages of at most 8 MiB each.")
        try:
            headers = delivery.metadata.get("headers") or {}
            rules = (*rules, *declared_masks(headers))
        except ValueError, AttributeError, TypeError, RecursionError:
            # A declaration on either side must protect the comparison as a whole.
            rules = (*rules, MaskRule("column", "decoded_text"))

    left, right = (project(message, rules, include_opaque=True) for message in messages)
    views = []
    for row in (left, right):
        view = {
            "metadata": {
                key: row[key]
                for key in (
                    "message_id",
                    "timestamp",
                    "source",
                    "vhost",
                    "exchange",
                    "routing_key",
                    "stream_offset",
                    "redelivered",
                    "decode_status",
                )
            },
            **{
                key: json.loads(row[key]) if row[key] is not None else None
                for key in ("properties", "headers")
            },
        }
        views.append(view)
    mode = "masked"
    if left["payload_json"] is not None and right["payload_json"] is not None:
        mode = "json"
        for view, row in zip(views, (left, right), strict=True):
            view["payload"] = json.loads(row["payload_json"])
    else:
        # Payloads with no safe projection on either side stay out of the comparison.
        a, b = (row.get("payload_bytes", row["decoded_text"]) for row in (left, right))
        if a is not None and b is not None:
            if isinstance(a, bytes) or isinstance(b, bytes):
                mode = "bytes"
                a = a if isinstance(a, bytes) else a.encode()
                b = b if isinstance(b, bytes) else b.encode()
                if a != b:
                    offset = next(
                        (n for n, (x, y) in enumerate(zip(a, b, strict=False)) if x != y),
                        min(len(a), len(b)),
                    )
                    for view, body in zip(views, (a, b), strict=True):
                        view["payload"] = (
                            f"{len(body)} bytes, hex at offset {offset}: "
                            f"{body[offset : offset + 32].hex(' ')}"
                        )
            else:
                mode = "text"
                views[0]["payload"], views[1]["payload"] = a, b

    ignored_set = set(ignored)

    def walk(a: Any, b: Any, path: str = "") -> Iterator[dict[str, Any]]:
        if path in ignored_set:
            return
        if (
            (isinstance(a, dict) or isinstance(b, dict))
            and (isinstance(a, dict) or a is MISSING)
            and (isinstance(b, dict) or b is MISSING)
        ):
            before, after = (value if isinstance(value, dict) else {} for value in (a, b))
            if before or after:
                for key in sorted(before.keys() | after.keys()):
                    child = key.replace("~", "~0").replace("/", "~1")
                    yield from walk(
                        before.get(key, MISSING), after.get(key, MISSING), f"{path}/{child}"
                    )
                return
        if (
            (isinstance(a, list) or isinstance(b, list))
            and (isinstance(a, list) or a is MISSING)
            and (isinstance(b, list) or b is MISSING)
        ):
            before, after = (value if isinstance(value, list) else [] for value in (a, b))
            for index in range(max(len(before), len(after))):
                yield from walk(
                    before[index] if index < len(before) else MISSING,
                    after[index] if index < len(after) else MISSING,
                    f"{path}/{index}",
                )
            if before or after:
                return
        if (
            a is not MISSING
            and b is not MISSING
            and type(a) is not type(b)
            and (isinstance(a, (dict, list)) or isinstance(b, (dict, list)))
        ):
            yield from walk(a, MISSING, path)
            yield from walk(MISSING, b, path)
            return
        if type(a) is type(b) and a == b:
            return
        change = {"path": path if len(path) <= 1024 else path[:1021] + "..."}
        for label, value in (("before", a), ("after", b)):
            if value is not MISSING:
                encoded = json.dumps(value, ensure_ascii=True)
                change[label] = value if len(encoded) <= 512 else encoded[:509] + "..."
        yield change

    changes = []
    for change in walk(views[0], views[1]):
        if len(changes) == 1000:
            return MessageDiff(mode, tuple(changes), True)
        changes.append(change)
    return MessageDiff(mode, tuple(changes), False)
