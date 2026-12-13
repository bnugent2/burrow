"""Deterministic graph and traffic scenarios for demos, tests and profiling."""

from math import sin

from burrow.live_topology.model import Edge, Graph, Key, Metrics, Node

SCENARIOS = ("fanout", "topic", "chain", "cycle", "large")


class Simulator:
    def __init__(self, scenario: str, count: int | None = None) -> None:
        self.scenario = scenario
        self.count = count or (300 if scenario == "large" else 5)

    def structure(self, scope: str | None, elapsed: float = 0) -> Graph:
        hosts = ("/", "delivery-lab") if scope is None else (scope,)
        nodes: dict[Key, Node] = {}
        edges = []
        for host in hosts:
            source = (host, "exchange", "delivery.events")
            nodes[source] = Node(source, "topic" if self.scenario == "topic" else "fanout", True)
            if self.scenario in {"chain", "cycle"}:
                router = (host, "exchange", "delivery.router")
                nodes[router] = Node(router, "direct", True)
                edges.append(Edge(source, router, "delivery.#"))
                if self.scenario == "cycle":
                    edges.append(Edge(router, source, "retry"))
                source = router
            for index in range(self.count):
                queue = (
                    host,
                    "queue",
                    f"{('archive', 'index', 'warehouse', 'audit', 'replay')[index % 5]}.{index + 1:03}",
                )
                worker = (host, "consumer", f"worker.{index + 1:03}")
                nodes[queue] = Node(queue, "quorum" if index % 3 else "stream", True)
                edges.append(Edge(source, queue, "delivery.updated" if index % 2 else "delivery.#"))
                if index != 2 or int(elapsed // 12) % 3 != 1:
                    nodes[worker] = Node(worker)
                    edges.append(Edge(queue, worker))
        return Graph(nodes, tuple(edges))

    def rates(self, graph: Graph, elapsed: float) -> dict[Key, Metrics]:
        results = {}
        for index, identity in enumerate(graph.nodes):
            rate = max(0, 12 + 13 * sin(elapsed * 0.42 + index))
            if identity[1] == "queue":
                backlog = int(
                    max(0, sin(elapsed * 0.20 + index)) * (1250 if index % 3 == 0 else 180)
                )
                results[identity] = Metrics(
                    rate, max(0, rate - backlog / 80), backlog, backlog // 8, 1
                )
            elif identity[1] == "exchange":
                results[identity] = Metrics(rate * self.count)
        return results
