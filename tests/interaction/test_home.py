import asyncio

import pytest

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.screens.home import REACTIONS, Mascot, TransmaxWordmark, Wordmark, mascot_pixels
from burrow.ui.widgets import ActivityLabel

pytestmark = pytest.mark.e2e


async def test_mascot_plays_reaction_and_returns_to_idle():
    app = BurrowApp(DemoBroker(), None)
    app.animation_level = "full"
    _, frames = mascot_pixels()
    async with app.run_test(size=(80, 24)) as pilot:
        mascot = app.query_one(Mascot)
        await pilot.pause(0.2)
        assert mascot.frame[0] == "idle" and mascot.frame[1] > 0

        def advance() -> None:
            assert mascot.frame_timer is not None
            mascot.frame_timer.stop()
            mascot.advance()

        mascot.frame = ("idle", len(frames["full"]["idle"]) - 1)
        mascot.idle_loops = 1
        advance()
        reaction = mascot.frame[0]
        assert reaction in REACTIONS
        assert mascot.previous is not None

        for _ in range(3):
            advance()
        mascot.frame = (reaction, len(frames["full"][reaction]) - 1)
        advance()
        assert mascot.frame[0] == "idle"

        app.switch_view("settings")
        await pilot.pause(0.1)
        frozen = mascot.frame
        assert mascot.frame_timer is None
        await asyncio.sleep(0.2)
        assert mascot.frame == frozen

        app.switch_view("home")
        await pilot.pause(0.1)
        assert mascot.frame_timer is not None


async def test_reduced_motion_and_activity_cleanup():
    app = BurrowApp(DemoBroker(), None)
    app.animation_level = "none"
    async with app.run_test(size=(120, 36)):
        mascot = app.query_one(Mascot)
        assert mascot.frame_timer is None
        assert mascot.frame == ("idle", 0)

        status = app.query_one("#home-status", ActivityLabel)
        status.show_activity("Checking broker…")
        assert str(status.render()) == "Checking broker…"
        status.rotate_note()
        assert str(status.render()).startswith("Checking broker…  ·  ")
        status.show_activity("Still checking broker…")
        assert str(status.render()).startswith("Still checking broker…  ·  ")
        status.update("Broker unavailable")
        status.rotate_note()
        assert status.activity_timer is None
        assert str(status.render()) == "Broker unavailable"


async def test_home_brand_and_actions_fit_after_resize():
    app = BurrowApp(DemoBroker(), None)
    app.animation_level = "none"
    async with app.run_test(size=(120, 36)) as pilot:
        brand = app.query_one(TransmaxWordmark)
        wordmark = app.query_one("#home-logo", Wordmark)
        for width, height in ((120, 36), (80, 24), (64, 24)):
            await pilot.resize_terminal(width, height)
            await pilot.pause()
            assert brand.render().plain == "TRANSMAX"
            assert brand.region.height == 1
            assert brand.region.bottom < wordmark.region.y
            assert len(wordmark.render().plain.splitlines()) == 4
            for selector in ("#home-setup", "#home-tagline", "#home-counts", "#home-sessions"):
                widget = app.query_one(selector)
                assert app.home.content_region.contains_region(widget.region)
        await pilot.resize_terminal(42, 24)
        await pilot.pause()
        assert wordmark.render().plain == "BURROW"
        assert not app.query_one(Mascot).display
