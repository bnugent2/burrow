import pytest
from textual.app import App, ComposeResult
from textual.widgets import Input, TabbedContent

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings
from burrow.ui.lazy import LazyView, after_build


class ProbeView(LazyView):
    def compose_body(self) -> ComposeResult:
        yield Input()

    def body_built(self) -> None:
        self.query_one(Input).value = "ready"

    @after_build
    def focus_input(self) -> None:
        self.query_one(Input).focus()


class ProbeApp(App[None]):
    def __init__(self) -> None:
        super().__init__()
        self.view = ProbeView()

    def compose(self) -> ComposeResult:
        yield self.view


async def test_lazy_callback_skips_a_removed_view(monkeypatch):
    app = ProbeApp()
    async with app.run_test(size=(80, 24)):
        calls = []
        with monkeypatch.context() as patch:
            patch.setattr(app, "call_later", calls.append)
            app.view.focus_input()
        await app.view.remove()
        await calls[0]()
        assert not app.view.built


async def test_lazy_build_skips_setup_if_pruned_during_recompose(monkeypatch):
    app = ProbeApp()
    async with app.run_test(size=(80, 24)):
        original = app.view.recompose

        async def recompose_then_prune():
            await original()
            await app.view.remove()

        monkeypatch.setattr(app.view, "recompose", recompose_then_prune)
        await app.view.ensure_built()
        assert not app.view.built


@pytest.mark.e2e
async def test_monitor_search_handles_the_first_open(tmp_path):
    app = BurrowApp(
        DemoBroker(),
        None,
        settings=Settings(check_updates=False),
        settings_path=tmp_path / "settings.json",
    )
    async with app.run_test(size=(80, 24)) as pilot:
        assert not app.monitor.built
        app.switch_view("monitor")
        app.action_search()
        await pilot.pause()
        assert app.monitor.built
        assert app.focused is app.query_one("#monitor-refresh")

        app.monitor.query_one(TabbedContent).active = "mon-queues"
        await pilot.pause()
        await pilot.press("slash")
        assert app.focused is app.query_one("#monitor-filter")
