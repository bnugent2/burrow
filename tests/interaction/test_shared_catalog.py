import asyncio
from contextlib import contextmanager

import pytest
from textual.widgets import Button, DataTable, Label

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.catalog.shared import INDEX, Bundle, CatalogIndex, bundle_path, digest
from burrow.catalog.shared_view import CatalogReviewScreen, SharedCatalogScreen
from burrow.catalog.store import MessageDraft
from burrow.catalog.transport import Artifact, CatalogSource
from burrow.catalog.workspace import SharedCatalogs

pytestmark = pytest.mark.e2e


async def until(predicate):
    async with asyncio.timeout(12):
        while not predicate():
            await asyncio.sleep(0.025)


async def test_shared_catalog_review_and_local_copy_at_compact_size(tmp_path, monkeypatch):
    entry = MessageDraft(
        "amqp",
        "",
        "fixture",
        '{"Secret":"test-only-value"}',
        title="Template fixture",
        key="example",
        masks=["/Secret"],
    )
    bundle = Bundle("fixtures", "Fixtures", "0.0.1", "0.0.0", "Initial", (entry,))
    raw = bundle.encode()
    files = {
        INDEX: Artifact(CatalogIndex(bundle.id, {bundle.version: digest(raw)}).encode()),
        bundle_path(bundle.version): Artifact(raw),
    }

    @contextmanager
    def connect(_source):
        class ReadOnly:
            def read(self, path, limit):
                return files.get(path)

        yield ReadOnly()

    path = tmp_path / "settings.json"
    workspace = SharedCatalogs(path, connect)
    workspace.add(CatalogSource("team", "https", "https://example.test/fixtures"))
    monkeypatch.setattr("burrow.publish.workspace.SharedCatalogs", lambda _: workspace)
    app = BurrowApp(DemoBroker(), None, settings_path=path, quiet=True)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("6")
        await pilot.pause()
        assert await pilot.click("#catalog-shared")
        await until(lambda: isinstance(app.screen, SharedCatalogScreen))
        screen = app.screen
        await until(lambda: bool(screen.sources))
        screen.query_one("#shared-sync", Button).press()
        await until(lambda: isinstance(app.screen, CatalogReviewScreen))
        await pilot.pause()
        assert "Template fixture" in app.screen.text
        assert workspace.state("team").current is None
        app.screen.query_one("#shared-confirm", Button).press()
        await until(lambda: screen.query_one("#shared-entries", DataTable).row_count == 1)
        await pilot.pause()
        screen.query_one("#shared-open", Button).press()
        await until(lambda: isinstance(app.screen, CatalogReviewScreen))
        await pilot.pause()
        assert "test-only-value" not in app.screen.text
        assert "[redacted]" in app.screen.text
        await pilot.press("escape")
        await pilot.pause()
        screen.query_one("#shared-copy", Button).press()
        await until(lambda: "Copied" in str(screen.query_one("#shared-status", Label).render()))
        (copy,) = app.publish_workspace.catalog.entries()
        assert copy.key != entry.key and copy.masks == entry.masks


async def test_release_form_creates_review_and_only_then_publishes(tmp_path, monkeypatch):
    from textual.widgets import Input, SelectionList, TextArea

    from burrow.catalog.shared_view import CatalogReleaseScreen

    files = {}
    sends = []

    @contextmanager
    def connect(_source):
        class Remote:
            def read(self, path, limit):
                return files.get(path)

            def publish(self, release, *, direct):
                sends.append(release)
                return "Pushed review branch."

        yield Remote()

    path = tmp_path / "release.json"
    workspace = SharedCatalogs(path, connect)
    workspace.add(CatalogSource("team", "git", "ssh://git@example.test/fixtures.git"))
    workspace.catalog.save(
        MessageDraft("amqp", "", "fixture", '{"State":"ready"}', title="Fixture", key="example")
    )
    monkeypatch.setattr("burrow.publish.workspace.SharedCatalogs", lambda _: workspace)
    app = BurrowApp(DemoBroker(), None, settings_path=path, quiet=True)
    async with app.run_test(size=(84, 26)) as pilot:
        await pilot.press("6")
        await pilot.pause()
        app.query_one("#catalog-shared", Button).press()
        await until(
            lambda: isinstance(app.screen, SharedCatalogScreen) and bool(app.screen.sources)
        )
        screen = app.screen
        await pilot.pause()
        screen.query_one("#shared-release", Button).press()
        await until(lambda: isinstance(app.screen, CatalogReleaseScreen))
        await pilot.pause()
        app.screen.query_one("#shared-release-entries", SelectionList).select("example")
        app.screen.query_one("#shared-release-id", Input).value = "team"
        app.screen.query_one("#shared-release-notes", TextArea).load_text("First release")
        app.screen.query_one("#shared-release-review", Button).press()
        await until(lambda: isinstance(app.screen, CatalogReviewScreen))
        await pilot.pause()
        assert "Fixture" in app.screen.text
        assert "First release" in app.screen.text
        assert not sends
        app.screen.query_one("#shared-confirm", Button).press()
        await until(lambda: bool(sends))
        assert sends[0].version == "0.0.1"
