from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from html.parser import HTMLParser
from importlib.metadata import PackageNotFoundError, version
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

import httpx
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import sys_tags
from packaging.utils import (
    InvalidSdistFilename,
    InvalidWheelFilename,
    parse_sdist_filename,
    parse_wheel_filename,
)
from packaging.version import Version

MAX_INDEX_SIZE = 2 * 1024 * 1024
DEFAULT_INDEX = (
    "https://artifactory.corp.itsq.com.au:443/artifactory/api/pypi/data-platform-python-local/simple"
)


class UpdateError(Exception):
    pass


def installed_version() -> str:
    try:
        return version("burrow")
    except PackageNotFoundError:
        return "0+uninstalled"


def validate_index(url: str) -> str:
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        _ = parts.port
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.query
            or parts.fragment
            or not parts.path.rstrip("/").endswith("/simple")
            or any(char.isspace() for char in url)
        ):
            raise ValueError
    except ValueError:
        raise ValueError(
            "Enter an HTTPS package index ending in /simple, without credentials."
        ) from None
    return url.rstrip("/")


def configured_index(override: str | None = None) -> str:
    """Return the active package index, preferring BURROW_UPDATE_INDEX over DEFAULT_INDEX."""
    raw = os.environ.get("BURROW_UPDATE_INDEX") if override is None else override
    stripped = "" if raw is None else raw.strip()
    return validate_index(stripped or DEFAULT_INDEX)


@dataclass(frozen=True)
class Distribution:
    filename: str
    requires_python: str = ""
    yanked: bool = False


class SimpleIndex(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.files: list[Distribution] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        href = fields.get("href")
        if tag == "a" and href:
            try:
                filename = PurePosixPath(unquote(urlsplit(href).path)).name
            except ValueError:
                return
            self.files.append(
                Distribution(
                    filename, fields.get("data-requires-python") or "", "data-yanked" in fields
                )
            )


def index_files(data: bytes, content_type: str) -> list[Distribution]:
    if content_type.split(";", 1)[0].strip() == "application/vnd.pypi.simple.v1+json":
        try:
            files = json.loads(data)["files"]
            if not isinstance(files, list):
                raise TypeError
            return [
                Distribution(
                    filename=item["filename"],
                    requires_python=item.get("requires-python") or "",
                    yanked=item.get("yanked", False) is not False,
                )
                for item in files
                if isinstance(item, dict)
                and isinstance(item.get("filename"), str)
                and (
                    item.get("requires-python") is None or isinstance(item["requires-python"], str)
                )
            ]
        except KeyError, ValueError, TypeError:
            raise UpdateError("The package index returned invalid JSON.") from None

    parser = SimpleIndex()
    parser.feed(data.decode("utf-8", errors="replace"))
    return parser.files


def latest_compatible(files: list[Distribution], current: Version) -> Version | None:
    platform = frozenset(sys_tags())
    python = ".".join(map(str, sys.version_info[:3]))
    candidates: list[Version] = []
    for item in files:
        if item.yanked:
            continue
        try:
            if item.requires_python and not SpecifierSet(item.requires_python).contains(
                python, prereleases=True
            ):
                continue
            if item.filename.endswith(".whl"):
                name, release, _, tags = parse_wheel_filename(item.filename)
                if platform.isdisjoint(tags):
                    continue
            else:
                name, release = parse_sdist_filename(item.filename)
        except InvalidSpecifier, InvalidSdistFilename, InvalidWheelFilename:
            continue
        if name == "burrow" and release > current and not release.is_prerelease:
            candidates.append(release)
    return max(candidates, default=None)


async def check_for_update(index: str, *, current: str | None = None) -> Version | None:
    index = validate_index(index)
    if not index:
        raise ValueError("Configure an update index first.")
    username = os.getenv("BURROW_UPDATE_USERNAME", os.getenv("UV_INDEX_BURROW_USERNAME", ""))
    password = os.getenv("BURROW_UPDATE_PASSWORD", os.getenv("UV_INDEX_BURROW_PASSWORD", ""))
    auth = (username, password) if username or password else None
    try:
        async with (
            httpx.AsyncClient(auth=auth, timeout=5, follow_redirects=False) as client,
            client.stream(
                "GET",
                f"{index}/burrow/",
                headers={"Accept": "application/vnd.pypi.simple.v1+json, text/html;q=0.9"},
            ) as response,
        ):
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > MAX_INDEX_SIZE:
                    raise UpdateError("The package index response is too large.")
        return latest_compatible(
            index_files(bytes(data), content_type), Version(current or installed_version())
        )
    except httpx.HTTPStatusError as exc:
        raise UpdateError(
            f"Could not check for updates (HTTP {exc.response.status_code})."
        ) from None
    except httpx.RequestError:
        raise UpdateError(
            "Could not reach the update index. Check the network and corporate certificate settings."
        ) from None
