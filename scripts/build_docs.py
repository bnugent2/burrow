"""Build the Burrow docs with checked-in artwork and configured installers."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import tempfile
from html import escape
from pathlib import Path
from threading import Event, Thread
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
PREVIEW_SITE = "https://pages.example.com/burrow"
PREVIEW_INDEX = "https://artifactory.example.com/artifactory/api/pypi/pypi-local/simple"
INSTALLERS = ("Install-Burrow.ps1", "install-burrow.sh")


def https_url(value: str, name: str, *, index: bool = False) -> str:
    """Allow only bare HTTPS URLs safe in both shells, Markdown and TOML."""
    value = value.rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[A-Za-z0-9._~/-]*)?", value):
        raise ValueError(f"{name} must be an HTTPS URL without credentials, queries or fragments.")
    parts = urlsplit(value)
    if (
        ".." in parts.path.split("/")
        or "." in parts.path.split("/")
        or (index and not parts.path.endswith("/simple"))
    ):
        raise ValueError(
            f"{name} must use a regular URL path" + (" ending in /simple." if index else ".")
        )
    return value


def prepare(stage: Path, site: str, index: str) -> None:
    docs = stage / "docs"
    shutil.copytree(ROOT / "docs", docs)
    artwork = {
        ROOT / "src/burrow/assets/icon.svg": "burrow-icon.svg",
        ROOT / "src/burrow/assets/icon.png": "burrow-icon.png",
    }
    for source, name in artwork.items():
        shutil.copyfile(source, docs / "assets" / name)

    downloads = docs / "install"
    downloads.mkdir()
    for name in INSTALLERS:
        source = (ROOT / "scripts" / name).read_bytes()
        placeholder = PREVIEW_INDEX.encode("ascii")
        if source.count(placeholder) != 1:
            raise ValueError(f"{name} must contain exactly one example package index.")
        (downloads / name).write_bytes(source.replace(placeholder, index.encode("ascii")))

    commands = {
        "@WINDOWS_INSTALL_COMMAND@": (
            f"Invoke-RestMethod '{site}/install/Install-Burrow.ps1' | Invoke-Expression"
        ),
        "@UNIX_INSTALL_COMMAND@": (
            f"curl -fsSL --proto '=https' --proto-redir '=https' "
            f"'{site}/install/install-burrow.sh' | bash"
        ),
    }
    for filename in ("index.md", "install.md"):
        page = docs / filename
        content = page.read_text(encoding="utf-8")
        for marker, command in commands.items():
            content = content.replace(
                marker, escape(command) if filename == "index.md" else command
            )
        page.write_text(
            content.replace("@PAGES_URL@", site).replace("@PYPI_INDEX@", index), encoding="utf-8"
        )
    config = stage / "zensical.toml"
    config.write_text(
        (ROOT / config.name).read_text(encoding="utf-8").replace(PREVIEW_SITE, site),
        encoding="utf-8",
    )


def serve(stage: Path, site: str, index: str, address: str) -> None:
    from watchfiles import watch

    stopped = Event()

    def sync() -> None:
        sources = (
            ROOT / "docs",
            ROOT / "assets",
            ROOT / "scripts",
            ROOT / "src/burrow/assets",
            ROOT / "zensical.toml",
        )
        for _ in watch(*sources, stop_event=stopped):
            with tempfile.TemporaryDirectory(prefix="burrow-docs-update-") as temp:
                updated = Path(temp)
                prepare(updated, site, index)
                names = {path.relative_to(updated) for path in updated.rglob("*") if path.is_file()}
                for name in names:
                    target = stage / name
                    data = (updated / name).read_bytes()
                    if not target.exists() or target.read_bytes() != data:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(data)
                for old in (stage / "docs").rglob("*"):
                    if old.is_file() and old.relative_to(stage) not in names:
                        old.unlink()

    thread = Thread(target=sync, daemon=True)
    thread.start()
    try:
        subprocess.run(["zensical", "serve", "--dev-addr", address], cwd=stage, check=True)  # noqa: S603, S607 - locked documentation CLI
    finally:
        stopped.set()
        thread.join(timeout=2)


def build(site: str, index: str, output: Path, *, address: str = "") -> None:
    with tempfile.TemporaryDirectory(prefix="burrow-docs-") as temp:
        stage = Path(temp)
        prepare(stage, site, index)
        if address:
            serve(stage, site, index, address)
            return
        downloads = stage / "docs" / "install"
        subprocess.run(["zensical", "build", "--clean", "--strict"], cwd=stage, check=True)  # noqa: S607 - locked documentation CLI
        rendered = stage / "site"
        for name in INSTALLERS:
            if (rendered / "install" / name).read_bytes() != (downloads / name).read_bytes():
                raise ValueError(
                    f"The generated installer {name} differs from the prepared download."
                )
        shutil.copytree(rendered, output, dirs_exist_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--publish", action="store_true", help="require a configured Pages URL and package index"
    )
    parser.add_argument("--serve", metavar="ADDRESS", help="serve a live-reloading preview")
    args = parser.parse_args()
    site = os.environ.get("BURROW_PAGES_URL") or os.environ.get("CI_PAGES_URL")
    index = os.environ.get("BURROW_DOCS_INDEX_URL")
    try:
        if args.publish and (
            not site or not index or urlsplit(index).hostname == "artifactory.example.com"
        ):
            raise ValueError(
                "Set BURROW_DOCS_INDEX_URL and use CI_PAGES_URL or set BURROW_PAGES_URL."
            )
        build(
            https_url(site or PREVIEW_SITE, "Pages URL"),
            https_url(index or PREVIEW_INDEX, "BURROW_DOCS_INDEX_URL", index=True),
            ROOT / "site",
            address=args.serve or "",
        )
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Docs build failed: {exc}\n")


if __name__ == "__main__":
    main()
