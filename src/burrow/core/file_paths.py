"""Path handling shared by terminal drops, the browser, and desktop dialogs."""

from __future__ import annotations

import os
import re
import shlex
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

PathMode = Literal["open", "save", "folder"]
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MULTIPLE = re.compile(r"\s+(?:/[^/]|[a-zA-Z]:[\\/]|\\\\|file://)")
SHELL_ESCAPE = re.compile(r"\\[\s'\x22\\()\[\]{}&;!#$`]")


def path_text(raw: str, *, windows: bool = os.name == "nt") -> str:
    """Decode one literal path, shell-escaped terminal path, or local file URI."""
    if len(raw) > 32_768:
        raise ValueError("Choose one path of at most 32 KiB.")
    value = raw.strip()
    lines = value.splitlines()
    if len(lines) > 1:
        paths = [line for line in lines if line.strip() and not line.startswith("#")]
        if len(paths) != 1 or not paths[0].casefold().startswith("file://"):
            raise ValueError("Drop one file or folder at a time.")
        value = paths[0]
    if not value or CONTROL.search(value):
        raise ValueError("Enter a file or folder path.")

    quoted = value[0] in "\"'"
    decoded = False
    if windows and quoted:
        quote = value[0]
        interior = value[1:-1]
        unescaped = interior.replace("''", "") if quote == "'" else interior
        if value[-1] != quote or quote in unescaped:
            raise ValueError("Drop one file or folder at a time.")
        value = interior.replace("''", "'") if quote == "'" else interior
        decoded = True
    elif not windows and (quoted or SHELL_ESCAPE.search(value)):
        try:
            tokens = shlex.split(value)
        except ValueError:
            tokens = []
        if len(tokens) == 1 and tokens[0]:
            value = tokens[0]
            decoded = True
        elif quoted or len(tokens) > 1:
            raise ValueError("Drop one file or folder at a time.")
    if not value:
        raise ValueError("Enter a file or folder path.")

    if value.casefold().startswith("file://"):
        if MULTIPLE.search(value):
            raise ValueError("Drop one file or folder at a time.")
        uri = urlsplit(value)
        path = unquote(uri.path, errors="strict")
        if (
            uri.username
            or uri.password
            or uri.port
            or uri.query
            or uri.fragment
            or CONTROL.search(path)
        ):
            raise ValueError("Choose a local file URI.")
        if uri.netloc.casefold() not in {"", "localhost"}:
            if windows:
                return f"\\\\{uri.netloc}" + path.replace("/", "\\")
            raise ValueError("Choose a file on the machine running Burrow.")
        if windows and re.match(r"/[a-zA-Z]:", path):
            path = path[1:].replace("/", "\\")
        if not path:
            raise ValueError("Choose a local file URI.")
        return path

    if re.match(r"\w+://", value):
        raise ValueError("Choose a file or folder, or use a local file URI.")
    if not decoded and MULTIPLE.search(value):
        raise ValueError("Drop one file or folder at a time.")
    return value


def resolve_path(raw: str, base: Path, *, literal: bool = False) -> Path:
    value = raw if literal else path_text(raw)
    path = os.path.abspath(base / Path(value).expanduser())
    if CONTROL.search(path):
        raise ValueError("Choose a path without control characters.")
    return Path(path)


def mode_at(path: Path) -> int | None:
    try:
        return path.stat().st_mode
    except FileNotFoundError:
        return None


def existing_folder(path: Path) -> Path:
    for candidate in (path, *path.parents):
        mode = mode_at(candidate)
        if mode is not None and stat.S_ISDIR(mode):
            return candidate
    return Path.cwd()


@dataclass(frozen=True)
class PathRequest:
    title: str
    mode: PathMode
    initial: str | Path = ""
    suffixes: tuple[str, ...] = ()
    existing: bool = False
    new_folder: bool = False

    def validate(self, path: Path) -> Path:
        mode = mode_at(path)
        if self.mode == "folder":
            if mode is not None and stat.S_ISDIR(mode):
                return path
            if mode is None and self.new_folder and not path.is_symlink():
                return path
            raise ValueError("Choose an existing folder.")
        if self.suffixes and path.suffix.casefold() not in self.suffixes:
            raise ValueError(f"Use a filename ending in {', '.join(self.suffixes)}.")
        if self.mode == "open":
            if mode is None or not stat.S_ISREG(mode):
                raise ValueError("Choose an existing file.")
            return path
        if mode is not None and not stat.S_ISREG(mode):
            raise ValueError("Choose a filename.")
        if not self.existing and (mode is not None or path.is_symlink()):
            raise ValueError("That file already exists. Choose a new filename.")
        if not self.new_folder and not path.parent.is_dir():
            raise ValueError("Choose an existing destination folder.")
        return path


def list_folder(folder: Path, *, folders_only: bool) -> list[tuple[Path, bool]]:
    rows = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if CONTROL.search(entry.name):
                continue
            try:
                directory = entry.is_dir()
                if directory or (not folders_only and entry.is_file()):
                    rows.append((Path(entry.path), directory))
            except OSError:
                continue
    return sorted(rows, key=lambda row: (not row[1], row[0].name.casefold(), row[0].name))
