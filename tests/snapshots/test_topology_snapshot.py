import asyncio

import pytest

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings


@pytest.mark.parametrize(
    ("size", "ascii_only", "monochrome", "theme"),
    [
        ((120, 40), False, False, "ember"),
        ((104, 32), True, True, "porcelain"),
        ((80, 24), False, False, "ember"),
    ],
    ids=("unicode-dark", "ascii-no-color", "compact-tree"),
)
def test_topology_map(snap_compare, monkeypatch, tmp_path, size, ascii_only, monochrome, theme):
    monkeypatch.delenv("NO_COLOR", raising=False)
    if monochrome:
        monkeypatch.setenv("NO_COLOR", "1")
    app = BurrowApp(
        DemoBroker(),
        None,
        theme=theme,
        settings_path=tmp_path / "settings.json",
        settings=Settings(theme=theme, reduced_motion=True, check_updates=False),
        topology_on_launch=True,
        topology_scenario="cycle",
        topology_ascii=ascii_only,
    )
    app.topology.map.clock = lambda: 10.0

    async def settle(pilot):
        async with asyncio.timeout(20):
            while not app.topology.map.graph.nodes:
                await asyncio.sleep(0.05)
        await pilot.pause()

    assert snap_compare(app, terminal_size=size, run_before=settle)
