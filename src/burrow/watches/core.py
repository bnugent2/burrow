"""Match only the shared masked message projection and rate-limit live watches."""

from __future__ import annotations

import asyncio
import json
import shlex
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from time import monotonic
from typing import Any

from burrow.core.masking import MaskRule
from burrow.core.payloads import match_values
from burrow.query.engine import QueryMessage, project
from burrow.routing.filter import RoutingFilter

MAX_MESSAGE_BYTES = 8 * 1024 * 1024
MAX_RULES = 16
MAX_SCOPES = 128


@dataclass(frozen=True)
class Condition:
    routes: tuple[RoutingFilter, ...]
    fields: tuple[tuple[str, str, str], ...]

    @classmethod
    def parse(cls, expression: str) -> Condition:
        if not isinstance(expression, str) or len(expression.encode()) > 4096:
            raise ValueError("Enter a condition of at most 4 KiB.")
        try:
            terms = shlex.split(expression)
        except ValueError:
            raise ValueError("Close any quotes in the condition.") from None
        if not 1 <= len(terms) <= 16:
            raise ValueError("Enter between 1 and 16 field=value terms.")
        routes = []
        fields = []
        for term in terms:
            field, equals, value = term.partition("=")
            domain, dot, path = field.partition(".")
            if equals and field == "routing_key":
                route = RoutingFilter(patterns=(value,)) if value else RoutingFilter(keys=("",))
                route.validate()
                routes.append(route)
            elif equals and dot and path and domain in {"header", "property", "json"}:
                fields.append((domain, path, value.casefold()))
            else:
                raise ValueError(
                    "Use routing_key, header.NAME, property.NAME or json.PATH followed by = and a value."
                )
        return cls(tuple(routes), tuple(fields))

    def matches(self, row: dict[str, Any]) -> bool:
        key = row["routing_key"]
        if self.routes and (
            not isinstance(key, str) or not all(route.matches(key) for route in self.routes)
        ):
            return False
        if not self.fields:
            return True
        return match_values(
            self.fields,
            headers=json.loads(row["headers"]) if row["headers"] is not None else None,
            properties=json.loads(row["properties"]) if row["properties"] is not None else None,
            payload=json.loads(row["payload_json"]) if row["payload_json"] is not None else None,
        )


@dataclass(frozen=True)
class WatchRule:
    name: str
    condition: str

    @cached_property
    def matcher(self) -> Condition:
        return Condition.parse(self.condition)

    def validate(self) -> None:
        if (
            not isinstance(self.name, str)
            or not self.name.strip()
            or len(self.name) > 64
            or any(not char.isprintable() for char in self.name)
        ):
            raise ValueError("Give each watch a printable name of up to 64 characters.")
        _ = self.matcher


def matches(
    message: QueryMessage,
    conditions: tuple[Condition, ...],
    masks: tuple[MaskRule, ...],
) -> bool:
    delivery = message.delivery
    if len(delivery.body) + len(delivery.properties.encode()) > MAX_MESSAGE_BYTES:
        return False
    try:
        row = project(message, masks)
        return any(condition.matches(row) for condition in conditions)
    except ValueError, RecursionError:
        return False


class WatchMonitor:
    def __init__(self, clock: Callable[[], float] = monotonic) -> None:
        self.clock = clock
        self.last_alert = float("-inf")

    async def observe(
        self,
        message: QueryMessage,
        rules: tuple[WatchRule, ...],
        masks: tuple[MaskRule, ...],
        cooldown: int,
    ) -> bool:
        if not rules or self.clock() - self.last_alert < cooldown:
            return False
        matched = await asyncio.to_thread(
            matches, message, tuple(rule.matcher for rule in rules), masks
        )
        now = self.clock()
        if matched and now - self.last_alert >= cooldown:
            self.last_alert = now
            return True
        return False
