from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings


def test_home_at_100_columns(snap_compare, monkeypatch, tmp_path):
    monkeypatch.delenv("NO_COLOR", raising=False)
    app = BurrowApp(
        DemoBroker(),
        None,
        theme="ember",
        settings=Settings(theme="ember", reduced_motion=True, check_updates=False),
        settings_path=tmp_path / "settings.json",
    )

    async def settle(pilot):
        await pilot.pause()

    assert snap_compare(app, terminal_size=(100, 30), run_before=settle)
