"""Local routing-key selection and topic filtering for captured deliveries."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from burrow.broker.client import topic_matches


@dataclass(frozen=True)
class RoutingFilter:
    keys: tuple[str, ...] = ()
    patterns: tuple[str, ...] = ()
    capture_only: bool = False

    @property
    def active(self) -> bool:
        return bool(self.keys or self.patterns)

    def matches(self, key: str) -> bool:
        if not self.active or key in self.keys:
            return True
        words = key.split(".") if key else []
        return any(topic_matches(pattern.split("."), words) for pattern in self.patterns)

    def validate(self) -> None:
        if (
            len(self.keys) + len(self.patterns) > 128
            or any(
                not isinstance(key, str) or len(key.encode()) > 255
                for key in (*self.keys, *self.patterns)
            )
            or type(self.capture_only) is not bool
        ):
            raise ValueError("Choose up to 128 keys and patterns of at most 255 bytes each.")


def load_filters(path: Path) -> dict[str, RoutingFilter]:
    try:
        with path.open("rb") as file:
            data = json.loads(file.read(32 * 1024 * 1024 + 1))
        if not isinstance(data, dict) or len(data) > 128:
            return {}
        result = {}
        for key, choices in data.items():
            item = RoutingFilter(
                tuple(choices["keys"]), tuple(choices["patterns"]), choices["capture_only"]
            )
            item.validate()
            if item.active:
                result[key] = item
        return result
    except OSError, ValueError, TypeError, KeyError, RecursionError:
        return {}
