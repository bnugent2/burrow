import os
import sys
from collections.abc import Callable
from pathlib import Path

from textual.app import App

from burrow.notifications.backends.bell import Bell
from burrow.notifications.backends.desktop import Desktop
from burrow.notifications.backends.osc import OSC
from burrow.notifications.backends.sound import Sound
from burrow.notifications.backends.toast import Toast
from burrow.notifications.dispatcher import Notifier
from burrow.notifications.environment import Environment, detect
from burrow.notifications.events import Notification, NotificationEvent
from burrow.notifications.settings import NotificationSettings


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
