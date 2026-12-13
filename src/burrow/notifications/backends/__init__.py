import logging
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Protocol

from burrow.notifications.environment import Environment
from burrow.notifications.events import Notification
from burrow.notifications.settings import NotificationSettings

log = logging.getLogger(__name__)


def best_effort[**P](send: Callable[P, Awaitable[bool]]) -> Callable[P, Awaitable[bool]]:
    @wraps(send)
    async def guarded(*args: P.args, **kwargs: P.kwargs) -> bool:
        try:
            return await send(*args, **kwargs)
        except Exception as exc:
            log.debug(
                "Notification channel %s skipped (%s)",
                getattr(send, "__qualname__", "send"),
                type(exc).__name__,
            )
            return False

    return guarded


class Backend(Protocol):
    name: str

    def available(self, env: Environment) -> bool: ...

    def send(
        self, notification: Notification, settings: NotificationSettings
    ) -> Awaitable[bool]: ...
