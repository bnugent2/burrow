import pytest
from textual.widgets import Label, Select

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings

pytestmark = pytest.mark.e2e


async def test_live_map_launch_search_trace_and_compact(tmp_path):
    app = BurrowApp(
        DemoBroker(),
        None,
        settings=Settings(reduced_motion=True),
        settings_path=tmp_path / "settings.json",
        topology_on_launch=True,
        topology_scenario="cycle",
    )
    async with app.run_test(size=(120, 40)) as pilot:
        live = app.topology.map
        await pilot.pause()
        assert live.opened and live.graph.nodes
        assert live.positions.back_edges
        assert live.timer is None
        assert "SIMULATED" in str(live.query_one("#live-map-status", Label).content)
        assert live.scope == "/"
        exchange = ("/", "exchange", "delivery.events")
        x, y = next(point for point, node in live.canvas.surface.hit.items() if node == exchange)
        offset = (x + 1, y + 1)  # Canvas has a one-cell border.
        await pilot.hover("#live-map-canvas", offset=offset)
        assert live.hovered == exchange
        await pilot.click("#live-map-canvas", offset=offset)
        assert live.selected == exchange
        await pilot.press("right", "t")
        assert live.selected is not None and live.trace == "upstream"
        assert live.query_one("#live-map-drawer").display
        await pilot.press("escape", "slash", *"warehouse", "enter")
        await pilot.pause()
        assert live.selected == ("/", "queue", "warehouse.003")
        before = live.camera.zoom
        await pilot.press("plus")
        assert live.camera.zoom > before
        await pilot.press("g")
        assert live.use_list and live.selected == ("/", "queue", "warehouse.003")
        live.query_one("#live-map-scope", Select).value = "all"
        await pilot.pause()
        assert {key[0] for key in live.graph.nodes} == {"/", "delivery-lab"}
        await pilot.resize_terminal(80, 24)
        await pilot.pause()
        assert live.compact and live.use_list
        await pilot.press("0")
        assert not live.opened


async def test_topology_reconnect_keeps_last_graph(tmp_path, monkeypatch):
    from burrow.broker.client import Broker
    from burrow.live_topology.api import TopologyError
    from burrow.live_topology.simulator import Simulator

    failure = False
    graph = Simulator("topic").structure("/")
    broker = Broker("http://localhost:15672", "amqp://localhost/", "viewer", "unused")

    async def broker_request(*_args, **_kwargs):
        return {"cluster_name": "test"}

    monkeypatch.setattr(broker, "request", broker_request)

    class SimulatedReader:
        def __init__(self, *_):
            pass

        async def close(self):
            pass

        async def vhosts(self):
            return ["/"]

        async def structure(self, _scope, *, definitions=False):
            if failure:
                raise TopologyError("Management API timed out.")
            return graph

        async def rates(self, _scope):
            return [], []

    monkeypatch.setattr("burrow.live_topology.ui.view.Reader", SimulatedReader)
    app = BurrowApp(
        broker,
        None,
        settings=Settings(reduced_motion=True, check_updates=False),
        settings_path=tmp_path / "settings.json",
        topology_on_launch=True,
    )
    async with app.run_test(size=(120, 40)) as pilot:
        live = app.topology.map
        await pilot.pause()
        assert set(live.graph.nodes) == set(graph.nodes)
        failure = True
        live.action_reload()
        await pilot.pause()
        status = live.query_one("#live-map-status", Label)
        assert "Reconnecting" in str(status.content)
        assert live.full == graph and live.sampled is not None
        failure = False
        live.action_reload()
        await pilot.pause()
        assert "Reconnecting" not in str(status.content)
