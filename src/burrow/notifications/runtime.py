import os
import sys
from collections.abc import Callable
from pathlib import Path

from textual.app import App

from .backends.bell import Bell
from .backends.desktop import Desktop
from .backends.osc import OSC
from .backends.sound import Sound
from .backends.toast import Toast
from .dispatcher import Notifier
from .environment import Environment, detect
from .events import Notification, NotificationEvent
from .settings import NotificationSettings


def environment(*, headless: bool = False, focused: bool | None = None) -> Environment:
    return detect(
        os.environ,
        platform=sys.platform,
        tty=sys.stdout.isatty(),
        headless=headless,
        container=Path("/.dockerenv").exists() or Path("/run/.containerenv").exists(),
        focused=focused,
    )


def app_notifier(app: App[None]) -> Notifier:
    def session() -> Environment:
        return environment(headless=app.is_headless, focused=app.app_focus)

    def write(sequence: str) -> None:
        if app._driver is not None:
            app._driver.write(sequence)
            app._driver.flush()

    return notifier(Toast(app), session, app.bell, write)


class ConsoleToast:
    name = "toast"

    def available(self, env: Environment) -> bool:
        return True

    async def send(self, notification: Notification, settings: NotificationSettings) -> bool:
        print(f"{notification.title} · {notification.message}")
        return True


def notifier(
    toast: Toast | ConsoleToast,
    session: Callable[[], Environment],
    ring: Callable[[], None],
    write: Callable[[str], None],
) -> Notifier:
    return Notifier(
        (toast, Bell(ring), Sound(sys.platform), Desktop(), OSC(write, session)),
        session,
    )


async def test_notification(event: NotificationEvent, settings: NotificationSettings) -> None:
    def write(text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()

    dispatcher = notifier(ConsoleToast(), environment, lambda: write("\a"), write)
    sound_status = await dispatcher.notify(
        Notification(event, "Burrow notification test", event.label, settings.min_duration_seconds),
        settings,
    )
    print(f"Sound: {sound_status}.")
