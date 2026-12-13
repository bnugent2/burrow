import asyncio

import pytest
from textual.widgets import Switch
from textual.widgets._toast import Toast

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.notifications import NotificationEvent, Notifier
from burrow.notifications.backends.toast import Toast as ToastBackend
from burrow.notifications.environment import detect

pytestmark = pytest.mark.e2e


async def wait_for_toast(app):
    async with asyncio.timeout(3):
        while not app.query(Toast):
            await asyncio.sleep(0.02)
    return app.query_one(Toast)


async def test_quiet_delivers_error_toast():
    app = BurrowApp(DemoBroker(), None, quiet=True)
    async with app.run_test(size=(100, 30), notifications=True) as pilot:
        app.notify("Export failed", title="Batch", event=NotificationEvent.FAILED)
        await pilot.pause()
        toast = await wait_for_toast(app)
        assert toast.has_class("-error")
        assert "Export failed" in str(toast.render())


async def test_backend_failure_leaves_pilot_responsive(monkeypatch):
    monkeypatch.delenv("BURROW_NOTIFY")

    class Failed:
        name = "sound"

        def available(self, env):
            return True

        async def send(self, notification, settings):
            raise RuntimeError("Audio not available.")

    app = BurrowApp(DemoBroker(), None)
    app.notifier = Notifier(
        [ToastBackend(app), Failed()],
        lambda: detect({}, platform="linux", tty=True),
    )
    async with app.run_test(size=(100, 30), notifications=True) as pilot:
        app.notify("Export failed", severity="error")
        await pilot.pause()
        assert "Export failed" in str((await wait_for_toast(app)).render())
        await pilot.press("1")
        await pilot.pause()
        assert app.topology.is_on_screen


async def test_notification_preferences_save_without_leaving_settings(tmp_path):
    app = BurrowApp(DemoBroker(), None, settings_path=tmp_path / "settings.json")
    async with app.run_test(size=(100, 30)) as pilot:
        app.switch_view("settings")
        await pilot.pause()
        app.settings_view.open_notifications()
        await pilot.pause()
        app.screen.query_one("#notify-sound", Switch).value = False
        await pilot.click("#notify-save")
        await pilot.pause()
        assert not app.settings.notifications.sound
        assert app.settings_view.is_on_screen
