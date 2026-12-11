"""Read-only routing diagnostics scoped to a single virtual host."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from .broker import Broker, DemoBroker, topic_matches

FIELDS = {
    "exchanges": (
        "name",
        "type",
        "durable",
        "auto_delete",
        "internal",
        "arguments",
        "policy",
        "operator_policy",
        "effective_policy_definition",
    ),
    "queues": (
        "name",
        "type",
        "durable",
        "exclusive",
        "auto_delete",
        "arguments",
        "policy",
        "operator_policy",
        "effective_policy_definition",
    ),
    "bindings": ("source", "destination", "destination_type", "routing_key", "arguments"),
    "policies": ("name", "pattern", "apply-to", "priority", "definition"),
    "operator-policies": ("name", "pattern", "apply-to", "priority", "definition"),
}


def row_key(section: str, item: dict) -> str:
    if section == "bindings":
        return json.dumps(
            [item.get(key) for key in FIELDS[section]], sort_keys=True, ensure_ascii=True
        )
    return str(item["name"])


def normalize_snapshot(vhost: str, data: dict) -> dict:
    return {
        "vhost": vhost,
        **{
            section: sorted(
                (
                    {key: item[key] for key in fields if key in item}
                    for item in data.get(section, [])
                ),
                key=lambda row: row_key(section, row),
            )
            for section, fields in FIELDS.items()
        },
    }


async def load_snapshot(broker: Broker | DemoBroker) -> dict:
    if isinstance(broker, DemoBroker):
        sources = await broker.topology()
        exchanges = [s for s in sources if s.kind == "Exchange"]
        return normalize_snapshot(
            broker.vhost,
            {
                "exchanges": [{"name": s.name, "type": s.exchange_type} for s in exchanges],
                "queues": [
                    {"name": s.name, "type": s.exchange_type}
                    for s in sources
                    if s.kind != "Exchange"
                ],
                "bindings": [
                    {
                        "source": s.name,
                        "destination": b.destination,
                        "destination_type": b.kind,
                        "routing_key": b.routing_key,
                        "arguments": b.arguments,
                    }
                    for s in exchanges
                    for b in await broker.bindings(s)
                ],
            },
        )
    result = await asyncio.gather(
        *(broker.resources(section) for section in FIELDS), return_exceptions=True
    )
    for section, items in zip(FIELDS, result, strict=True):
        if section in {"exchanges", "queues", "bindings"} and isinstance(items, BaseException):
            raise items
    snapshot = normalize_snapshot(
        broker.vhost,
        {
            section: items if isinstance(items, list) else []
            for section, items in zip(FIELDS, result, strict=True)
        },
    )
    snapshot["unavailable"] = [
        section
        for section, items in zip(FIELDS, result, strict=True)
        if isinstance(items, BaseException)
    ]
    return snapshot


def policy_definition(snapshot: dict, section: str, name: str | None) -> dict:
    return next(
        (row.get("definition") or {} for row in snapshot[section] if row["name"] == name), {}
    )


def effective_arguments(resource: dict, snapshot: dict) -> dict:
    arguments = dict(resource.get("effective_policy_definition") or {})
    for key, value in (resource.get("arguments") or {}).items():
        arguments[key.removeprefix("x-")] = value
    for key, value in policy_definition(
        snapshot, "operator-policies", resource.get("operator_policy")
    ).items():
        current = arguments.get(key)
        if isinstance(value, (int, float)) and isinstance(current, (int, float)):
            if key == "delivery-limit" and -1 in (value, current):
                value = max(current, value)
            else:
                value = min(current, value)
        arguments[key] = value
    return arguments


def trace(snapshot: dict, exchange: str, key: str, headers: dict) -> tuple[list[str], list[str]]:
    exchanges = {item["name"]: item for item in snapshot["exchanges"]}
    queues = {item["name"] for item in snapshot["queues"]}
    bindings: dict[str, list[dict]] = {}
    for row in snapshot["bindings"]:
        bindings.setdefault(row["source"], []).append(row)
    notes: set[str] = set()
    words = key.split(".") if key else []

    visits = 0

    def visit(name: str, visited: set[str]) -> set[str]:
        nonlocal visits
        visits += 1
        if len(visited) >= 128 or visits > 10_000:
            notes.add("Trace limit reached. Results can be incomplete.")
            return set()
        if name == "":
            return {key} if key in queues else set()
        if name in visited:
            notes.add(f"Routing cycle at {name}")
            return set()
        item = exchanges.get(name)
        if item is None:
            notes.add(f"Exchange {name} not visible in this snapshot")
            return set()
        kind = item.get("type")
        if kind not in {"direct", "topic", "fanout", "headers"}:
            notes.add(f"Exchange {name} uses unsupported routing type {kind}.")
            return set()
        destinations = set()
        matched = False
        for row in bindings.get(name, []):
            pattern = row.get("routing_key", "")
            if kind == "direct" and pattern != key:
                continue
            if kind == "topic" and not topic_matches(pattern.split(".") if pattern else [], words):
                continue
            if kind == "headers":
                args = row.get("arguments") or {}
                mode = args.get("x-match", "all")
                checks = [
                    h in headers
                    and (
                        wanted is None
                        or (type(headers[h]) is type(wanted) and headers[h] == wanted)
                    )
                    for h, wanted in args.items()
                    if h != "x-match" and (not h.startswith("x-") or mode.endswith("-with-x"))
                ]
                if not (any(checks) if mode.startswith("any") else all(checks)):
                    continue
            matched = True
            target = row["destination"]
            if row["destination_type"] == "exchange":
                destinations.update(visit(target, visited | {name}))
            else:
                destinations.add(target)
        props = effective_arguments(item, snapshot)
        alternate = props.get("alternate-exchange")
        if isinstance(alternate, str) and not matched:
            notes.add(f"{name} may use alternate exchange {alternate or '(default)'}")
            destinations.update(visit(alternate, visited | {name}))
        return destinations

    if exchange and exchanges.get(exchange, {}).get("internal"):
        return [], ["Clients cannot publish directly to an internal exchange."]
    destinations = sorted(visit(exchange, set()))
    if snapshot.get("unavailable"):
        notes.add("Some policy data was unavailable. Alternate routes can be incomplete.")
    return destinations, sorted(notes)


def policy_report(snapshot: dict, kind: str, name: str) -> list[str]:
    section = "exchanges" if kind == "Exchange" else "queues"
    item = next((row for row in snapshot[section] if row["name"] == name), None)
    if item is None:
        return []
    regular = item.get("policy")
    operator = item.get("operator_policy")
    layers = [
        ("Regular policy", policy_definition(snapshot, "policies", regular)),
        ("Declared argument", item.get("arguments") or {}),
        ("Operator policy", policy_definition(snapshot, "operator-policies", operator)),
    ]
    lines = [f"Policy {regular or 'none'} · Operator policy {operator or 'none'}"]
    for title, values in layers:
        for key, value in sorted(values.items()):
            lines.append(f"{title} · {key} = {json.dumps(value, ensure_ascii=True)}")
    if effective := item.get("effective_policy_definition"):
        lines.append("Broker-reported effective policy")
        lines.extend(
            f"  {key} = {json.dumps(value, ensure_ascii=True)}"
            for key, value in sorted(effective.items())
        )
    args = effective_arguments(item, snapshot)
    dead = args.get("dead-letter-exchange")
    if dead is not None:
        lines.append(f"Dead-letter exchange → {dead or '(default)'}")
        if key := args.get("dead-letter-routing-key"):
            lines.append(f"  Dead-letter routing key · {key}")
    if args:
        lines.append("Resolved arguments")
        lines.extend(
            f"  {key} = {json.dumps(value, ensure_ascii=True)}"
            for key, value in sorted(args.items())
        )
    if snapshot.get("unavailable"):
        lines.append("Unavailable: " + ", ".join(snapshot["unavailable"]))
    return lines


def compare_file(snapshot: dict, path: Path) -> list[str]:
    with path.open("rb") as file:
        data = file.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("The snapshot is larger than 8 MiB.")
    previous = json.loads(data)
    if not isinstance(previous, dict) or not {"vhost", *FIELDS} <= previous.keys():
        raise ValueError("Choose a scoped topology snapshot created by Burrow.")
    lines = [f"Saved {previous['vhost']} → current {snapshot['vhost']}"]
    for section in FIELDS:
        if any(section in item.get("unavailable", ()) for item in (snapshot, previous)):
            lines.append(f"? {section}: data unavailable")
            continue
        old = {row_key(section, row): row for row in previous[section]}
        new = {row_key(section, row): row for row in snapshot[section]}
        lines.extend(f"+ {section} {key}" for key in sorted(new.keys() - old.keys()))
        lines.extend(f"- {section} {key}" for key in sorted(old.keys() - new.keys()))
        lines.extend(
            f"~ {section} {key}" for key in sorted(old.keys() & new.keys()) if old[key] != new[key]
        )
    return lines if len(lines) > 1 else [*lines, "No changes."]
