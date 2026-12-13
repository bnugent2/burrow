from pathlib import Path

import pytest
from textual.widgets import Button, Input, Select, Switch, TabbedContent

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Profile, Settings

pytestmark = pytest.mark.e2e


async def test_agent_preferences_and_profile_opt_ins_persist(tmp_path: Path):
    path = tmp_path / "settings.json"
    config = Settings(profile="dev", profiles={"dev": Profile("dev", environment="non-production")})
    config.save(path)
    app = BurrowApp(DemoBroker(), None, settings=config, settings_path=path)
    async with app.run_test(size=(100, 30)) as pilot:
        app.switch_view("settings")
        await pilot.pause()
        view = app.settings_view
        view.query_one("#cfg-profile", Select).value = "dev"
        await pilot.pause()
        snapshots = view.query_one("#cfg-agent_snapshots", Switch)
        publish = view.query_one("#cfg-agent_publish", Switch)
        assert not snapshots.value and not publish.value
        for switch in (snapshots, publish):
            switch.focus()
            await pilot.press("space")
        view.query_one("#cfg-save-profile", Button).focus()
        await pilot.press("enter")
        await pilot.pause()
        saved = Settings.load(path)
        assert saved.profiles["dev"].agent_snapshots and saved.profiles["dev"].agent_publish

        view.query_one(TabbedContent).active = "cfg-preferences"
        await pilot.pause()
        logging = view.query_one("#cfg-agent_audit", Switch)
        assert logging.value
        logging.focus()
        await pilot.press("space")
        folder = view.query_one("#cfg-agent_export_dir", Input)
        folder.value = str(tmp_path)
        view.query_one("#cfg-save-preferences", Button).focus()
        await pilot.press("enter")
        await pilot.pause()
        saved = Settings.load(path)
        assert not saved.agent_audit and saved.agent_export_dir == str(tmp_path)
        assert saved.profiles["dev"].agent_publish
