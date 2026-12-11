"""Read-only graph data and rate attribution, independent of the terminal."""

from collections import Counter
from dataclasses import dataclass, field, replace
from math import isfinite
from typing import Any

Key = tuple[str, str, str]


@dataclass(frozen=True)
class Node:
    key: Key
    subtype: str = ""
    durable: bool | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    count: int = 1

    @property
    def name(self) -> str:
        return self.key[2] or "(default)"

    @property
    def kind(self) -> str:
        return self.key[1]


@dataclass(frozen=True)
class Edge:
    source: Key
    target: Key
    routing_key: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Graph:
    nodes: dict[Key, Node]
    edges: tuple[Edge, ...]


@dataclass(frozen=True)
class GraphDiff:
    added: frozenset[Key]
    removed: frozenset[Key]


def diff(before: Graph, after: Graph) -> GraphDiff:
    return GraphDiff(
        frozenset(after.nodes.keys() - before.nodes.keys()),
        frozenset(before.nodes.keys() - after.nodes.keys()),
    )


@dataclass(frozen=True)
class Metrics:
    publish: float = 0
    deliver: float = 0
    ready: int = 0
    unacked: int = 0
    consumers: int = 0

    @property
    def active(self) -> bool:
        return bool(self.publish or self.deliver or self.ready or self.unacked)


def number(value: Any) -> float:
    return float(value) if isinstance(value, int | float) and isfinite(value) and value >= 0 else 0


def obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def key(row: dict, kind: str, column: str = "name") -> Key | None:
    vhost, name = row.get("vhost"), row.get(column)
    if isinstance(vhost, str) and isinstance(name, str):
        return vhost, kind, name
    return None


def parse_graph(
    exchanges: list[dict], queues: list[dict], bindings: list[dict], consumers: list[dict]
) -> Graph:
    nodes = {}
    edges = []
    for kind, rows in (("exchange", exchanges), ("queue", queues)):
        for row in rows:
            if (identity := key(row, kind)) is not None:
                durable = row.get("durable")
                nodes[identity] = Node(
                    identity,
                    str(row.get("type") or ""),
                    durable if isinstance(durable, bool) else None,
                    obj(row.get("arguments")),
                )
    for row in bindings:
        kind = row.get("destination_type")
        if kind not in ("exchange", "queue"):
            continue
        source, target = key(row, "exchange", "source"), key(row, kind, "destination")
        if source in nodes and target in nodes:
            edges.append(
                Edge(source, target, str(row.get("routing_key") or ""), obj(row.get("arguments")))
            )
    bound = {edge.target for edge in edges if edge.source[2] == ""}
    for identity in nodes:
        vhost, kind, name = identity
        default = (vhost, "exchange", "")
        if kind == "queue" and default in nodes and identity not in bound:
            edges.append(Edge(default, identity, name))
    for row in consumers:
        target = key(obj(row.get("queue")), "queue")
        tag = row.get("consumer_tag")
        if target in nodes and isinstance(tag, str):
            channel = obj(row.get("channel_details")).get("name") or ""
            identity = (target[0], "consumer", f"{tag} · {channel}" if channel else tag)
            nodes[identity] = Node(identity, "inactive" if row.get("active") is False else "")
            edges.append(Edge(target, identity))
    return Graph(
        nodes,
        tuple(
            sorted(
                edges,
                key=lambda edge: (
                    edge.source,
                    edge.target,
                    edge.routing_key,
                ),
            )
        ),
    )


def visible_graph(
    graph: Graph, metrics: dict[Key, Metrics], *, active_only: bool, expanded: frozenset[Key]
) -> Graph:
    nodes = graph.nodes
    edges = graph.edges
    if active_only:
        active = {identity for identity, value in metrics.items() if value.active}
        visible = set(active)
        visible.update(
            point
            for edge in edges
            if edge.source in active or edge.target in active
            for point in (edge.source, edge.target)
        )
        nodes = {identity: node for identity, node in nodes.items() if identity in visible}
        edges = tuple(edge for edge in edges if edge.source in nodes and edge.target in nodes)
    groups = Counter(identity[:2] for identity in nodes)
    mapping = {}
    clustered = {}
    for identity, node in nodes.items():
        vhost, kind, _ = identity
        group = (vhost, "cluster", kind)
        if groups[(vhost, kind)] > 60 and group not in expanded:
            mapping[identity] = group
            clustered[group] = Node(group, kind, count=groups[(vhost, kind)])
        else:
            clustered[identity] = node
    remapped = {}
    for edge in edges:
        source = mapping.get(edge.source, edge.source)
        target = mapping.get(edge.target, edge.target)
        if source == target and source != edge.source:
            continue
        grouped = source != edge.source or target != edge.target
        identity = (source, target, "" if grouped else edge.routing_key)
        if grouped:
            remapped[identity] = Edge(source, target)
        else:
            remapped[(source, target, len(remapped))] = edge
    return Graph(clustered, tuple(remapped.values()))


def edge_rates(graph: Graph, metrics: dict[Key, Metrics]) -> list[float]:
    incoming = Counter(edge.target for edge in graph.edges)
    consumers = {
        key
        for key, node in graph.nodes.items()
        if node.kind == "consumer" or (node.kind == "cluster" and node.subtype == "consumer")
    }
    outgoing = Counter(edge.source for edge in graph.edges if edge.target in consumers)
    rates = []
    for edge in graph.edges:
        if edge.target in consumers:
            rate = (
                metrics.get(edge.source, Metrics()).deliver / outgoing[edge.source]
                if graph.nodes[edge.target].subtype != "inactive"
                else 0
            )
        else:
            rate = metrics.get(edge.target, Metrics()).publish / incoming[edge.target]
        rates.append(rate)
    return rates


class RateHistory:
    def __init__(self) -> None:
        self.previous: dict[tuple[Key, str], tuple[float, float]] = {}
        self.metrics: dict[Key, Metrics] = {}

    def update(self, queues: list[dict], exchanges: list[dict], now: float) -> dict[Key, Metrics]:
        result = {}
        counters = {}
        for kind, rows in (("queue", queues), ("exchange", exchanges)):
            for row in rows:
                if (identity := key(row, kind)) is None:
                    continue
                values = []
                stats = obj(row.get("message_stats"))
                old = self.metrics.get(identity)
                for name, field_name in (
                    ("publish", "publish_in" if kind == "exchange" else "publish"),
                    ("deliver", "deliver_get"),
                ):
                    sample = obj(stats.get(f"{field_name}_details")).get("rate")
                    counter = stats.get(field_name)
                    if isinstance(counter, int | float):
                        previous, then = self.previous.get((identity, name), (counter, now))
                        counters[identity, name] = (counter, now)
                        if sample is None and now > then:
                            sample = (counter - previous) / (now - then)
                    rate = number(sample)
                    values.append(rate if old is None else 0.65 * rate + 0.35 * getattr(old, name))
                result[identity] = Metrics(
                    *values,
                    int(number(row.get("messages_ready"))),
                    int(number(row.get("messages_unacknowledged"))),
                    int(number(row.get("consumers"))),
                )
        self.previous, self.metrics = counters, result
        return result


def aggregate(graph: Graph, metrics: dict[Key, Metrics]) -> dict[Key, Metrics]:
    result = dict(metrics)
    for vhost, kind, group in graph.nodes:
        if kind != "cluster":
            continue
        members = [value for identity, value in metrics.items() if identity[:2] == (vhost, group)]
        result[vhost, kind, group] = Metrics(
            sum(item.publish for item in members),
            sum(item.deliver for item in members),
            sum(item.ready for item in members),
            sum(item.unacked for item in members),
            sum(item.consumers for item in members),
        )
    return result


def interpolate(before: Metrics, after: Metrics, progress: float) -> Metrics:
    return replace(
        after,
        publish=before.publish + (after.publish - before.publish) * progress,
        deliver=before.deliver + (after.deliver - before.deliver) * progress,
        ready=round(before.ready + (after.ready - before.ready) * progress),
        unacked=round(before.unacked + (after.unacked - before.unacked) * progress),
    )
