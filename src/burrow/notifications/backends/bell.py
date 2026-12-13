from collections.abc import Callable

from burrow.notifications.backends import best_effort
from burrow.notifications.environment import Environment
from burrow.notifications.events import Notification
from burrow.notifications.settings import NotificationSettings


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
