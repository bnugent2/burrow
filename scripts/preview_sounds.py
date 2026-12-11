"""Audition the original, bundled sounds in an interactive terminal."""

import asyncio
import os

from burrow.notifications import NotificationEvent, NotificationSettings
from burrow.notifications.runtime import test_notification


async def preview() -> None:
    settings = NotificationSettings(osc="off", info_external=True).effective(os.environ)
    for event in NotificationEvent:
        await test_notification(event, settings)


if __name__ == "__main__":
    asyncio.run(preview())
