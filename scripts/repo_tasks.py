"""Small cross-platform helpers for just recipes."""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from importlib.resources import files
from pathlib import Path


def run(*args: str) -> None:
    subprocess.run(args, check=True)  # noqa: S603 - only repository command arguments


def integration() -> None:
    if not os.environ.get("CI") and not os.environ.get("BROKER_URL"):
        try:
            with socket.create_connection(("127.0.0.1", 25672), timeout=1):
                pass
        except OSError:
            try:
                run("docker", "compose", "up", "-d", "--wait")
            except FileNotFoundError, subprocess.CalledProcessError:
                sys.exit("Start Docker or set BROKER_URL to a reachable test broker.")
    run(
        "uv",
        "run",
        "--locked",
        "--extra",
        "proto",
        "--extra",
        "zstd",
        "pytest",
        "-m",
        "integration",
    )


async def smoke() -> None:
    from burrow.app import BurrowApp
    from burrow.broker.client import DemoBroker

    if not files("burrow").joinpath("py.typed").is_file():
        sys.exit("Missing packaged py.typed marker.")
    for asset in ("icon.png", "icon.ico", "icon.svg", "icon-square.svg"):
        if not files("burrow").joinpath("assets", asset).is_file():
            sys.exit(f"Missing packaged asset: {asset}")
    for sound in ("done", "error", "attention", "info"):
        if not files("burrow").joinpath("assets", "sounds", f"{sound}.wav").is_file():
            sys.exit(f"Missing packaged notification sound: {sound}.wav")
    async with BurrowApp(DemoBroker(), None).run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        if not pilot.app.home.is_on_screen:
            sys.exit("Burrow did not open its home screen.")


def wheel_smoke() -> None:
    wheels = list(Path("dist").glob("*.whl"))
    if len(wheels) != 1:
        sys.exit("Expected exactly one wheel under dist/.")
    wheel = str(wheels[0].resolve())
    run("uvx", "--from", wheel, "burrow", "--version")
    run("uvx", "--from", wheel, "burrow", "--help")
    run("uvx", "--from", wheel, "burrow", "notify-test", "--quiet", "--event", "error")
    run("uv", "run", "--no-project", "--with", wheel, "python", __file__, "smoke")


def doctor() -> None:
    for tool in ("uv", "just", "mise", "git", "docker"):
        if shutil.which(tool):
            run(tool, "--version")
        elif tool == "docker":
            print("Docker is optional for unit tests and docs.")
        else:
            sys.exit(f"Install {tool} and add it to PATH.")


def coverage() -> None:
    run(
        "uv",
        "run",
        "--locked",
        "--extra",
        "proto",
        "--extra",
        "zstd",
        "pytest",
        "-n",
        "auto",
        "--maxprocesses=4",
        "--cov=burrow",
        "--cov-report=term-missing",
        "--cov-report=xml:coverage.xml",
        "--junitxml=junit.xml",
    )
    if base := os.environ.get("CI_MERGE_REQUEST_DIFF_BASE_SHA"):
        run(
            "uv",
            "run",
            "--locked",
            "diff-cover",
            "coverage.xml",
            "--compare-branch",
            base,
            "--fail-under",
            "80",
        )


def coverage_fast() -> None:
    run(
        "uv",
        "run",
        "--locked",
        "--extra",
        "proto",
        "--extra",
        "zstd",
        "pytest",
        "-n",
        "auto",
        "--maxprocesses=4",
        "-m",
        "not integration and not e2e",
        "--cov=burrow",
        "--cov-fail-under=0",
        "--cov-report=term-missing",
        "--cov-report=xml:coverage.xml",
        "--junitxml=junit.xml",
    )


def audit() -> None:
    with tempfile.TemporaryDirectory() as directory:
        requirements = str(Path(directory) / "requirements.txt")
        run(
            "uv",
            "export",
            "--quiet",
            "--locked",
            "--no-emit-project",
            "--all-extras",
            "--format",
            "requirements-txt",
            "--output-file",
            requirements,
        )
        run("pip-audit", "--disable-pip", "--no-deps", "--require-hashes", "-r", requirements)


def clean() -> None:
    for name in ("dist", "site", ".pytest_cache", ".ruff_cache", ".ty_cache", "reports"):
        path = Path(name)
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
    for name in (".coverage", "coverage.xml", "junit.xml", "SHA256SUMS", "sbom.cdx.json"):
        Path(name).unlink(missing_ok=True)


def main() -> None:
    tasks = {
        "doctor": doctor,
        "coverage": coverage,
        "coverage-fast": coverage_fast,
        "integration": integration,
        "audit": audit,
        "clean": clean,
        "wheel-smoke": wheel_smoke,
        "smoke": lambda: asyncio.run(asyncio.wait_for(smoke(), timeout=20)),
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=tasks)
    tasks[parser.parse_args().task]()


if __name__ == "__main__":
    main()
