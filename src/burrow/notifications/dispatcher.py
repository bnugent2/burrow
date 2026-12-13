import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, replace
from time import monotonic

from burrow.notifications.backends import Backend
from burrow.notifications.environment import Environment
from burrow.notifications.events import Notification, NotificationEvent
from burrow.notifications.settings import NotificationSettings

log = logging.getLogger(__name__)


@dataclass
class Burst:
    last: Notification
    count: int = 1


class Notifier:
    def __init__(
        self,
        backends: Iterable[Backend],
        environment: Callable[[], Environment],
        *,
        clock: Callable[[], float] = monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.backends = {backend.name: backend for backend in backends}
        self.environment = environment
        self.clock = clock
        self.sleep = sleep
        self.next_external = float("-inf")
        self.bursts: dict[tuple[NotificationEvent, str], Burst] = {}

    async def notify(self, notification: Notification, settings: NotificationSettings) -> str:
        key = notification.event, notification.title
        if burst := self.bursts.get(key):
            burst.last = notification
            burst.count += 1
            return "skipped (grouped with a recent notification)"
        gap = settings.debounce_ms / 1000
        if gap:
            burst = Burst(notification)
            self.bursts[key] = burst
            try:
                await self.sleep(gap)
            finally:
                self.bursts.pop(key, None)
            if burst.count > 1:
                notification = replace(
                    burst.last,
                    message=f"{burst.last.message} ({burst.count} notifications)",
                )
        env = self.environment()
        visual = settings.toast and await self.send("toast", notification, settings, env)
        if not settings.enabled:
            return "skipped (external notifications are disabled)"
        if not env.terminal:
            return (
                "skipped (output is not an interactive terminal)"
                if not env.tty
                else ("skipped (terminal notifications are disabled in this session)")
            )
        if not self.eligible(notification, settings, env):
            return "skipped (this event is not configured to notify externally)"
        now = self.clock()
        if now < self.next_external:
            return "skipped (another alert just fired)"
        self.next_external = now + gap
        return await self.external(notification, settings, env, visual)

    @staticmethod
    def eligible(
        notification: Notification,
        settings: NotificationSettings,
        env: Environment,
    ) -> bool:
        match notification.event:
            case NotificationEvent.DONE:
                return env.focused is False or (notification.duration or 0) >= (
                    settings.min_duration_seconds
                )
            case NotificationEvent.ATTENTION:
                return not (env.focused is True and notification.prompt_visible)
            case NotificationEvent.INFO:
                return settings.info_external
            case NotificationEvent.FAILED:
                return True

    async def external(
        self,
        notification: Notification,
        settings: NotificationSettings,
        env: Environment,
        visual: bool,
    ) -> str:
        safe = notification.external(settings.show_details)
        can_show = not settings.only_when_unfocused or env.focused is not True
        popup = (
            can_show
            and settings.desktop
            and env.local
            and await self.send("desktop", safe, settings, env)
        )
        if can_show and not popup and settings.osc != "off":
            popup = await self.send("osc", safe, settings, env)
        if not (visual or popup):
            return "skipped (no visual notification was delivered)"
        sound_enabled = settings.sound and settings.sound_volume > 0
        sound = (
            sound_enabled and env.local and await self.send("sound", notification, settings, env)
        )
        urgent = notification.event in (NotificationEvent.FAILED, NotificationEvent.ATTENTION)
        if (
            notification.event is not NotificationEvent.INFO
            and not sound
            and (settings.bell or (urgent and sound_enabled and not popup))
        ):
            await self.send("bell", notification, settings, env)
        if sound:
            return "played"
        if not sound_enabled:
            return "skipped (sound is disabled or the volume is zero)"
        if not env.local:
            return "skipped (local audio is unavailable over SSH, in containers, or in WSL)"
        return "unavailable (no audio player succeeded)"

    async def send(
        self,
        name: str,
        notification: Notification,
        settings: NotificationSettings,
        env: Environment,
    ) -> bool:
        try:
            backend = self.backends.get(name)
            return bool(
                backend and backend.available(env) and await backend.send(notification, settings)
            )
        except Exception as exc:
            log.debug("Notification backend %s skipped (%s)", name, type(exc).__name__)
            return False
