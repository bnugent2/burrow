from collections.abc import Callable

from burrow.notifications.backends import best_effort
from burrow.notifications.environment import Environment
from burrow.notifications.events import Notification
from burrow.notifications.settings import NotificationSettings


def escape(protocol: str, title: str, body: str, *, tmux: bool = False) -> str:
    # Strip controls and delimiter characters from all text crossing the terminal boundary.
    title = "".join(ch for ch in title if ch.isprintable() and ch != ";")[:120]
    body = "".join(ch for ch in body if ch.isprintable() and ch != ";")[:600]
    parts = {
        "9": [f"9;{title} · {body}"],
        "777": [f"777;notify;{title};{body}"],
        "99": [f"99;i=burrow:d=0:p=title;{title}", f"99;i=burrow:d=1:p=body;{body}"],
    }[protocol]
    sequence = "".join(f"\x1b]{part}\x1b\\" for part in parts)
    return "\x1bPtmux;" + sequence.replace("\x1b", "\x1b\x1b") + "\x1b\\" if tmux else sequence


class OSC:
    name = "osc"

    def __init__(
        self, write: Callable[[str], None], environment: Callable[[], Environment]
    ) -> None:
        self.write = write
        self.environment = environment

    def available(self, env: Environment) -> bool:
        return env.terminal

    @best_effort
    async def send(self, notification: Notification, settings: NotificationSettings) -> bool:
        env = self.environment()
        protocol = env.protocol if settings.osc == "auto" else settings.osc
        if protocol not in ("9", "777", "99"):
            return False
        self.write(escape(protocol, notification.title, notification.message, tmux=env.tmux))
        return True
