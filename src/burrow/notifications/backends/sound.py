import asyncio
import shutil
from contextlib import suppress
from importlib import import_module
from pathlib import Path
from typing import Protocol, cast

from burrow.notifications.assets import sound_path
from burrow.notifications.backends import best_effort
from burrow.notifications.environment import Environment
from burrow.notifications.events import Notification
from burrow.notifications.settings import NotificationSettings


class WindowsSound(Protocol):
    SND_FILENAME: int
    SND_ASYNC: int
    SND_NODEFAULT: int

    def PlaySound(self, sound: str, flags: int, /) -> None: ...


def player_args(player: str, path: Path, volume: float) -> tuple[str, ...]:
    flags = {
        "afplay": ("-v", str(volume)),
        "pw-play": ("--volume", str(volume)),
        "paplay": ("--volume", str(round(volume * 65536))),
        "aplay": ("-q",),
    }
    return (*flags[player], str(path))


class Sound:
    name = "sound"

    def __init__(self, platform: str) -> None:
        self.platform = platform

    def available(self, env: Environment) -> bool:
        return env.local and self.platform in ("win32", "darwin", "linux")

    @best_effort
    async def send(self, notification: Notification, settings: NotificationSettings) -> bool:
        if not settings.sound_volume:
            return False
        with sound_path(notification.event, settings.sound_dir) as path:
            if self.platform == "win32":
                winsound = cast(WindowsSound, import_module("winsound"))
                await asyncio.to_thread(
                    winsound.PlaySound,
                    str(path),
                    winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
                )
                return True
            players = ("afplay",) if self.platform == "darwin" else ("pw-play", "paplay", "aplay")
            for player in players:
                if binary := shutil.which(player):
                    with suppress(OSError, TimeoutError):
                        if await self.play(
                            binary, *player_args(player, path, settings.sound_volume)
                        ):
                            return True
        return False

    @staticmethod
    async def play(binary: str, *args: str) -> bool:
        process = await asyncio.create_subprocess_exec(  # noqa: S603 - resolved OS player, no shell
            binary,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            return await asyncio.wait_for(process.wait(), timeout=5) == 0
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
