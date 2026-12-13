"""Mask structured message data before it crosses an inspection boundary."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

MASK_HEADER = "x-burrow-mask"
REDACTED = "[redacted]"


@dataclass(frozen=True)
class MaskRule:
    target: str
    path: str
    action: str = "redact"

    def validate(self) -> None:
        if self.target not in {"json", "header", "property", "column"}:
            raise ValueError("Mask target must be json, header, property or column.")
        if self.action not in {"redact", "hash"}:
            raise ValueError("Mask action must be redact or hash.")
        if not isinstance(self.path, str) or not self.path or len(self.path) > 1024:
            raise ValueError("Enter a mask path of up to 1,024 characters.")
        if self.target == "json" and not self.path.startswith("/"):
            raise ValueError("JSON mask paths use JSON Pointer, for example /customer/email.")


def declared_masks(headers: dict) -> tuple[MaskRule, ...]:
    """Read an additive array of JSON Pointers from the message header."""
    values = [value for key, value in headers.items() if key.casefold() == MASK_HEADER]
    rules = []
    for value in values:
        if isinstance(value, str) and len(value) <= 16_384:
            try:
                value = json.loads(value)
            except ValueError, RecursionError:
                value = None
        if not isinstance(value, list) or len(value) > 128:
            raise ValueError("Invalid message mask declaration.")
        for path in value:
            rule = MaskRule("json", path)
            rule.validate()
            rules.append(rule)
    return tuple(rules)


def replace_value(value: Any, action: str) -> str:
    if action == "redact":
        return REDACTED
    data = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("ascii")).hexdigest()


def mask_json(payload: Any, rules: tuple[MaskRule, ...]) -> Any:
    if not rules:
        return payload
    # Apply children before hashing a parent so parent hashes respect child rules.
    paths: dict[tuple[str, ...], str] = {}
    for rule in rules:
        parts = tuple(
            part.replace("~1", "/").replace("~0", "~") for part in rule.path[1:].split("/")
        )
        if rule.action == "redact" or parts not in paths:
            paths[parts] = rule.action

    for parts, action in sorted(paths.items(), key=lambda item: -len(item[0])):
        container = payload
        for index, part in enumerate(parts):
            if isinstance(container, list):
                if not part.isascii() or not part.isdecimal() or len(part) > 12:
                    break
                index_key = int(part)
                if str(index_key) != part or index_key >= len(container):
                    break
                if index == len(parts) - 1:
                    container[index_key] = replace_value(container[index_key], action)
                else:
                    container = container[index_key]
            elif isinstance(container, dict) and part in container:
                if index == len(parts) - 1:
                    container[part] = replace_value(container[part], action)
                else:
                    container = container[part]
            else:
                break
    return payload


def mask_fields(fields: dict, rules: tuple[MaskRule, ...]) -> None:
    actions: dict[str, str] = {}
    for rule in rules:
        key = rule.path.casefold()
        if rule.action == "redact" or key not in actions:
            actions[key] = rule.action
    for key, value in fields.items():
        if (action := actions.get(key.casefold())) is not None:
            fields[key] = replace_value(value, action)
