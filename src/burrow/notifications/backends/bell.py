from collections.abc import Callable

from ..environment import Environment
from ..events import Notification
from ..settings import NotificationSettings
from . import best_effort


class Bell:
    name = "bell"

    def __init__(self, ring: Callable[[], None]) -> None:
        self.ring = ring

    def available(self, env: Environment) -> bool:
        return env.terminal

    @best_effort
    async def send(self, notification: Notification, settings: NotificationSettings) -> bool:
        self.ring()
        return True
