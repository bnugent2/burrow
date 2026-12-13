"""Regenerate the README screenshot from a fixed Textual terminal."""

import asyncio
from pathlib import Path

from burrow.app import BurrowApp
from burrow.broker.client import DemoBroker
from burrow.core.config import Settings


async def record() -> None:
    app = BurrowApp(
        DemoBroker(),
        None,
        theme="ember",
        settings=Settings(theme="ember", reduced_motion=True, check_updates=False),
    )
    async with app.run_test(size=(112, 36)) as pilot:
        await pilot.pause()
        target = Path("docs/assets/burrow-demo.svg")
        target.write_text(app.export_screenshot(title="Burrow · Offline demo"), encoding="utf-8")
        print(target)


if __name__ == "__main__":
    asyncio.run(record())
