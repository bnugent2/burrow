from collections.abc import Generator
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

from burrow.notifications.events import NotificationEvent


@contextmanager
def sound_path(event: NotificationEvent, directory: str = "") -> Generator[Path]:
    name = f"{event.value}.wav"
    if directory:
        override = Path(directory).expanduser() / name
        if override.is_file():
            yield override
            return
    path = files("burrow").joinpath("assets", "sounds", name)
    if not isinstance(path, Path) or not path.is_file():
        raise FileNotFoundError(name)
    yield path
