"""Deterministic layered layout with explicit feedback edges."""

from collections import defaultdict, deque
from dataclasses import dataclass
from itertools import pairwise
from statistics import mean

from burrow.live_topology.model import Graph, Key
from burrow.live_topology.render import Point


@dataclass(frozen=True)
class Layout:
    positions: dict[Key, Point]
    back_edges: frozenset[int]
    width: int
    height: int


def place(graph: Graph, previous: Layout | None = None) -> Layout:
    forward: dict[Key, list[tuple[int, Key]]] = defaultdict(list)
    for index, edge in enumerate(graph.edges):
        forward[edge.source].append((index, edge.target))
    seen: set[Key] = set()
    active: set[Key] = set()
    back = set()
    for root in sorted(graph.nodes):
        if root in seen:
            continue
        seen.add(root)
        active.add(root)
        stack = [(root, iter(forward[root]))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                stack.pop()
                active.remove(node)
                continue
            index, dest = child
            if dest in active:
                back.add(index)
            elif dest not in seen:
                seen.add(dest)
                active.add(dest)
                stack.append((dest, iter(forward[dest])))

    inbound: dict[Key, list[Key]] = defaultdict(list)
    outbound: dict[Key, list[Key]] = defaultdict(list)
    for index, edge in enumerate(graph.edges):
        if index not in back:
            inbound[edge.target].append(edge.source)
            outbound[edge.source].append(edge.target)
    layers = {
        identity: {"exchange": 0, "queue": 1, "consumer": 2}.get(
            node.subtype if node.kind == "cluster" else node.kind, 0
        )
        for identity, node in graph.nodes.items()
    }
    pending = {identity: len(inbound[identity]) for identity in layers}
    ready = deque(sorted(identity for identity, count in pending.items() if not count))
    while ready:
        node = ready.popleft()
        for dest in outbound[node]:
            layers[dest] = max(layers[dest], layers[node] + 1)
            pending[dest] -= 1
            if not pending[dest]:
                ready.append(dest)

    vhosts: dict[str, dict[int, list[Key]]] = defaultdict(lambda: defaultdict(list))
    for identity, layer in layers.items():
        vhosts[identity[0]][layer].append(identity)
    old = previous.positions if previous else {}
    positions = {}
    offset = 2
    for _, groups in sorted(vhosts.items()):
        height = max(map(len, groups.values()))
        order = {}
        for column in sorted(groups):
            groups[column].sort(key=lambda node: (old.get(node, (0, 10**9))[1], node))
            order.update({node: index for index, node in enumerate(groups[column])})
        # Preserve the ordering of existing members on refresh. New lanes use two sweeps.
        if not any(node in old for column in groups.values() for node in column):
            for neighbors, reverse in ((inbound, False), (outbound, True)):
                for column in sorted(groups, reverse=reverse):

                    def rank(
                        node: Key,
                        neighbors: dict[Key, list[Key]] = neighbors,
                        order: dict[Key, int] = order,
                    ) -> tuple[float, Key]:
                        adjacent = neighbors[node]
                        return (
                            mean(order[dest] for dest in adjacent) if adjacent else order[node],
                            node,
                        )

                    groups[column].sort(key=rank)
                    order.update({node: index for index, node in enumerate(groups[column])})
        for column, members in groups.items():
            target_rows = [
                offset + (height - len(members)) * 2 + index * 4 for index in range(len(members))
            ]
            previous_rows = [
                old.get(node, (0, y))[1] for node, y in zip(members, target_rows, strict=True)
            ]
            ceiling = offset + (height - 1) * 4
            if all(offset <= y <= ceiling for y in previous_rows) and all(
                b - a >= 4 for a, b in pairwise(previous_rows)
            ):
                target_rows = previous_rows
            for node, y in zip(members, target_rows, strict=True):
                positions[node] = (3 + column * 31, y)
        offset += height * 4 + 3
    return Layout(positions, frozenset(back), 24 + 31 * max(layers.values(), default=0), offset)
