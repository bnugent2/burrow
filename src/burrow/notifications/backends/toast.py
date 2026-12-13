from textual.app import App

from burrow.notifications.backends import best_effort
from burrow.notifications.environment import Environment
from burrow.notifications.events import Notification
from burrow.notifications.settings import NotificationSettings


class Toast:
    name = "toast"

    def __init__(self, app: App[None]) -> None:
        self.app = app

    def available(self, env: Environment) -> bool:
        return True

    @best_effort
    async def send(self, notification: Notification, settings: NotificationSettings) -> bool:
        App.notify(
            self.app,
            notification.message,
            title=notification.title,
            severity=notification.severity or notification.event.severity,
            timeout=notification.timeout,
            markup=notification.markup,
        )
        return True
