"""Read-only routing diagnostics scoped to a single virtual host."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

from burrow.broker.client import Broker, BrokerError, DemoBroker, segment, topic_matches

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


async def load_snapshot(broker: Broker | DemoBroker, vhost: str | None = None) -> dict:
    scope = broker.vhost if vhost is None else vhost
    if not scope or len(scope.encode()) > 255:
        raise ValueError("Enter a virtual host name of up to 255 bytes.")
    if isinstance(broker, DemoBroker):
        if scope != broker.vhost:
            raise BrokerError("The simulator only provides the / virtual host.")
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
        *(
            broker.resources(section)
            if scope == broker.vhost
            else broker.management_list(f"{section}/{segment(scope)}")
            for section in FIELDS
        ),
        return_exceptions=True,
    )
    for section, items in zip(FIELDS, result, strict=True):
        if section in {"exchanges", "queues", "bindings"} and isinstance(items, BaseException):
            raise items
    snapshot = normalize_snapshot(
        scope,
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


@dataclass(frozen=True)
class BindingDecision:
    exchange: str
    destination: str
    kind: str
    pattern: str
    matched: bool
    reason: str


@dataclass(frozen=True)
class RouteResult:
    destinations: list[str]
    notes: list[str]
    bindings: list[BindingDecision]


def binding_result(
    kind: str, pattern: str, key: str, arguments: dict, headers: dict
) -> tuple[bool, str]:
    if kind == "direct":
        matches = pattern == key
        return (
            matches,
            "Routing key equals the binding key."
            if matches
            else "Routing key differs from the binding key.",
        )
    if kind == "topic":
        matches = topic_matches(
            pattern.split(".") if pattern else [], key.split(".") if key else []
        )
        return (
            matches,
            "Routing key matches the topic pattern."
            if matches
            else "Routing key fails the topic pattern.",
        )
    if kind == "fanout":
        return True, "Fanout includes every binding."
    mode = arguments.get("x-match")
    if mode not in ("all", "any", "all-with-x", "any-with-x"):
        mode = "all"
    checks = []
    for name, wanted in arguments.items():
        if name == "x-match" or (name.startswith("x-") and not mode.endswith("-with-x")):
            continue
        if name not in headers:
            checks.append("missing")
        elif wanted is None or (type(headers[name]) is type(wanted) and headers[name] == wanted):
            checks.append("matched")
        else:
            checks.append("different")
    count = checks.count("matched")
    matches = count > 0 if mode.startswith("any") else count == len(checks)
    return (
        matches,
        f"x-match={mode}: {count}/{len(checks)} headers matched, {checks.count('missing')} missing, {checks.count('different')} different.",
    )


def dry_run(snapshot: dict, exchange: str, key: str, headers: dict) -> RouteResult:
    exchanges = {item["name"]: item for item in snapshot["exchanges"]}
    queues = {item["name"] for item in snapshot["queues"]}
    bindings: dict[str, list[dict]] = {}
    for row in snapshot["bindings"]:
        bindings.setdefault(row["source"], []).append(row)
    notes: set[str] = set()
    decisions: list[BindingDecision] = []
    destinations: set[str] = set()
    seen: set[str] = set()
    active: set[str] = set()

    def record(decision: BindingDecision) -> None:
        if len(decisions) < 10_000:
            decisions.append(decision)
        else:
            notes.add("Binding explanations are limited to the first 10,000.")

    def visit(name: str) -> None:
        if name in active:
            notes.add(f"Routing cycle at {name}")
        if name in seen:
            return
        if len(active) >= 128 or len(seen) >= 10_000:
            notes.add("Trace limit reached. Results can be incomplete.")
            return
        seen.add(name)
        if name == "":
            matched = key in queues
            record(
                BindingDecision(
                    name,
                    key,
                    "queue",
                    key,
                    matched,
                    "Default exchange uses the queue name."
                    if matched
                    else "No visible queue has that name.",
                )
            )
            if matched:
                destinations.add(key)
            return
        item = exchanges.get(name)
        if item is None:
            notes.add(f"Exchange {name} not visible in this snapshot")
            return
        kind = item.get("type")
        if kind not in {"direct", "topic", "fanout", "headers"}:
            notes.add(f"Exchange {name} uses unpredictable routing type {kind}.")
            return
        active.add(name)
        matched = []
        for row in bindings.get(name, []):
            pattern = row.get("routing_key", "")
            selected, reason = binding_result(
                kind, pattern, key, row.get("arguments") or {}, headers
            )
            target, target_kind = row["destination"], row["destination_type"]
            record(BindingDecision(name, target, target_kind, pattern, selected, reason))
            if selected:
                matched.append((target, target_kind))
        for target, target_kind in matched:
            if target_kind == "exchange":
                visit(target)
            elif target in queues:
                destinations.add(target)
            else:
                notes.add(f"Queue {target} not visible in this snapshot")
        alternate = effective_arguments(item, snapshot).get(
            "alternate-exchange",
            policy_definition(snapshot, "policies", item.get("policy")).get("alternate-exchange"),
        )
        if isinstance(alternate, str) and not matched:
            notes.add(
                f"{name} uses alternate exchange {alternate or '(default)'} because no binding matched."
            )
            visit(alternate)
        active.remove(name)

    if exchange and exchanges.get(exchange, {}).get("internal"):
        return RouteResult([], ["Clients cannot publish directly to an internal exchange."], [])
    visit(exchange)
    if snapshot.get("unavailable"):
        notes.add("Some policy data was unavailable. Alternate routes can be incomplete.")
    if "CC" in headers or "BCC" in headers:
        notes.add(
            "This dry run uses the supplied routing key only. Sender-selected distribution is not modeled."
        )
    return RouteResult(sorted(destinations), sorted(notes), decisions)


def trace(snapshot: dict, exchange: str, key: str, headers: dict) -> tuple[list[str], list[str]]:
    result = dry_run(snapshot, exchange, key, headers)
    return result.destinations, result.notes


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
