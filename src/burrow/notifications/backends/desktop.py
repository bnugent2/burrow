import asyncio
from importlib import import_module
from importlib.util import find_spec
from typing import Protocol, cast

from burrow.notifications.backends import best_effort
from burrow.notifications.environment import Environment
from burrow.notifications.events import Notification
from burrow.notifications.settings import NotificationSettings


class DesktopClient(Protocol):
    async def get_capabilities(self) -> frozenset[object]: ...

    async def has_authorisation(self) -> bool: ...

    async def request_authorisation(self) -> bool: ...

    async def send(self, *, title: str, message: str) -> object: ...


class Desktop:
    name = "desktop"

    def __init__(self) -> None:
        self.client: DesktopClient | None = None
        self.requested_permission = False

    def available(self, env: Environment) -> bool:
        return env.local and env.graphical and find_spec("desktop_notifier") is not None

    @best_effort
    async def send(self, notification: Notification, settings: NotificationSettings) -> bool:
        async with asyncio.timeout(5):
            if self.client is None:
                self.client = cast(
                    DesktopClient,
                    import_module("desktop_notifier").DesktopNotifier(app_name="Burrow"),
                )
            if not await self.client.get_capabilities():
                return False
            if not self.requested_permission:
                self.requested_permission = True
                if not await self.client.request_authorisation():
                    return False
            elif not await self.client.has_authorisation():
                return False
            await self.client.send(title=notification.title, message=notification.message)
        return True
