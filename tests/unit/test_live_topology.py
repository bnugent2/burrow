import httpx
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from burrow.live_topology.api import Reader, TopologyError
from burrow.live_topology.layout import place
from burrow.live_topology.model import (
    Edge,
    Graph,
    Metrics,
    Node,
    RateHistory,
    edge_rates,
    parse_graph,
)
from burrow.live_topology.render import Emitter, ease, particles, route, wire
from burrow.live_topology.simulator import Simulator


@given(st.sets(st.tuples(st.integers(0, 11), st.integers(0, 11)), max_size=50))
@settings(max_examples=50)
def test_layout_places_every_node_and_flags_cycles(pairs):
    keys = [("/", "exchange", str(index)) for index in range(12)]
    graph = Graph(
        {key: Node(key) for key in keys},
        tuple(Edge(keys[a], keys[b]) for a, b in sorted(pairs)),
    )
    layout = place(graph)
    assert layout == place(graph)
    assert layout == place(graph, layout)
    assert layout.positions.keys() == graph.nodes.keys()
    assert len(set(layout.positions.values())) == len(keys)
    for i, edge in enumerate(graph.edges):
        if i not in layout.back_edges:
            assert layout.positions[edge.source][0] < layout.positions[edge.target][0]


def test_default_binding_consumer_and_attribution():
    queue = {"name": "jobs", "vhost": "/"}
    graph = parse_graph(
        [{"vhost": "/", "name": ""}, {"vhost": "/", "name": "work"}],
        [queue],
        [
            {
                "vhost": "/",
                "source": "work",
                "destination": "jobs",
                "destination_type": "queue",
                "routing_key": "jobs",
            }
        ],
        [
            {"consumer_tag": "worker", "queue": queue},
            {"queue": queue, "active": False, "consumer_tag": "idle"},
        ],
    )
    rates = {}
    for edge, rate in zip(
        graph.edges, edge_rates(graph, {("/", "queue", "jobs"): Metrics(20, 8)}), strict=True
    ):
        rates[edge.source[2], edge.target[2]] = rate
    assert rates == {
        ("", "jobs"): 10,
        ("work", "jobs"): 10,
        ("jobs", "worker"): 4,
        ("jobs", "idle"): 0,
    }


def test_counter_fallback_and_reset_smoothing():
    history = RateHistory()
    queue = {"name": "jobs", "vhost": "/"}
    identity = ("/", "queue", "jobs")
    assert (
        history.update([queue | {"message_stats": {"publish": 70}}], [], 1)[identity].publish == 0
    )
    assert (
        history.update([queue | {"message_stats": {"publish": 90}}], [], 3)[identity].publish == 6.5
    )
    assert (
        history.update([queue | {"message_stats": {"publish": 2}}], [], 4)[identity].publish < 6.5
    )


def test_particles_are_deterministic_and_capped():
    path = wire((0, 2), (20, 6))
    assert path[0] == (0, 2) and path[-1] == (20, 6)
    emitters = [Emitter(path, 100, float(index)) for index in range(500)]
    assert particles(emitters, 1.25, 9) == particles(emitters, 1.25, 9)
    assert len(particles(emitters, 1.25, 9)) <= 27
    assert not particles([Emitter(path, 0, 0)], 1.25)
    assert ease(0.5) == 0.5
    assert route((-4, 3), (20, 3), 6, 8) == tuple((x, 3) for x in range(6))


@pytest.mark.parametrize("scenario", ("fanout", "topic", "chain", "cycle", "large"))
def test_simulator_determinism_and_outages(scenario):
    simulator = Simulator(scenario)
    graph = simulator.structure("/")
    assert graph == simulator.structure("/")
    assert simulator.rates(graph, 5) == simulator.rates(graph, 5)
    assert len(simulator.structure("/", 15).nodes) == len(graph.nodes) - 1
    assert {node[0] for node in simulator.structure(None).nodes} == {"/", "delivery-lab"}


async def test_reader_encodes_scope_and_only_sends_get():
    seen = []

    def respond(request):
        seen.append(request)
        path = request.url.raw_path.split(b"?")[0]
        if b"queues" in path:
            page = int(request.url.params["page"])
            return httpx.Response(
                200,
                json={
                    "page_count": 2,
                    "items": [
                        {"vhost": "team/dev", "name": f"jobs-{page}"},
                    ],
                },
            )
        return httpx.Response(200, json=[])

    reader = Reader(
        "https://example.test", ("member", "secret"), transport=httpx.MockTransport(respond)
    )
    try:
        graph = await reader.structure("team/dev")
        with pytest.raises(TopologyError, match="outside"):
            await reader.rows("rebalance/queues", None)
        assert set(graph.nodes) == {
            ("team/dev", "queue", "jobs-1"),
            ("team/dev", "queue", "jobs-2"),
        }
        assert all(request.method == "GET" for request in seen)
        assert all(b"/team%2Fdev" in request.url.raw_path for request in seen)
    finally:
        await reader.close()


@pytest.mark.parametrize("status", [401, 403, 500, None])
async def test_reader_returns_safe_failures(status):
    def respond(request):
        if status is None:
            raise httpx.ReadTimeout("classified secret")
        return httpx.Response(status, text="classified secret")

    reader = Reader(
        "https://example.test", ("member", "secret"), transport=httpx.MockTransport(respond)
    )
    try:
        with pytest.raises(TopologyError, match="denied|timed out|HTTP 500") as error:
            await reader.vhosts()
        assert "secret" not in str(error.value)
    finally:
        await reader.close()


def test_incremental_append_does_not_move_unaffected_exchange_column():
    graph = Simulator("fanout").structure("/")
    initial = place(graph)
    extra = ("/", "queue", "z-new")
    grown = Graph(graph.nodes | {extra: Node(extra)}, graph.edges)
    current = place(grown, initial)
    exchange = ("/", "exchange", "delivery.events")
    assert current.positions[exchange] == initial.positions[exchange]
    assert extra in current.positions


async def test_definition_snapshot_uses_scoped_get_and_ignores_other_sections():
    def respond(request):
        assert request.method == "GET"
        assert request.url.raw_path == b"/api/definitions/%2F"
        return httpx.Response(
            200,
            json={
                "exchanges": [{"name": "", "type": "direct"}],
                "queues": [{"name": "jobs"}],
                "bindings": None,
                "users": [{"name": "private", "password_hash": "secret"}],
            },
        )

    reader = Reader(
        "https://example.test", ("member", "secret"), transport=httpx.MockTransport(respond)
    )
    try:
        graph = await reader.structure("/", definitions=True)
        assert set(graph.nodes) == {("/", "exchange", ""), ("/", "queue", "jobs")}
        assert graph.edges[0].routing_key == "jobs"
    finally:
        await reader.close()


def test_clustered_queue_traffic_includes_delivery_rate():
    from burrow.live_topology.model import aggregate, visible_graph

    simulator = Simulator("large", 65)
    original = simulator.structure("/")
    metrics = simulator.rates(original, 2)
    graph = visible_graph(original, metrics, active_only=False, expanded=frozenset())
    rates = dict(
        zip(
            ((edge.source[2], edge.target[2]) for edge in graph.edges),
            edge_rates(graph, aggregate(graph, metrics)),
            strict=True,
        )
    )
    assert rates["queue", "consumer"] > 0
