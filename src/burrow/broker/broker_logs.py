"""Read-only log streaming for the broker's active deployment."""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import suppress

from burrow.broker.client import BrokerError
from burrow.broker.kube import kubeconfig_args
from burrow.broker.local_broker import inspect_broker, require_local_engine
from burrow.core.config import Profile

TAIL_LINES = 200
MAX_LINE_BYTES = 8192


def kubernetes_log_command(
    profile: Profile, pod: str, *, follow: bool, previous: bool
) -> list[str]:
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,252}", pod):
        raise ValueError("Select a RabbitMQ pod.")
    return [
        "kubectl",
        *kubeconfig_args(profile.kubeconfig),
        "--context",
        profile.context,
        "--namespace",
        profile.namespace,
        "logs",
        f"pod/{pod}",
        "--all-containers=true",
        "--timestamps=true",
        "--prefix=true",
        f"--tail={TAIL_LINES}",
        *(["--previous=true"] if previous else ["--follow=true"] if follow else []),
    ]


async def docker_log_command(
    container: str,
    *,
    follow: bool,
) -> tuple[list[str], dict[str, str]]:
    endpoint = await require_local_engine()
    owned = await inspect_broker(container, endpoint)
    if not re.fullmatch(r"[0-9a-f]{64}", owned.id):
        raise BrokerError("Docker returned an invalid container identifier.")
    env = {
        key: val for key, val in os.environ.items() if key not in {"DOCKER_CONTEXT", "DOCKER_HOST"}
    }
    return (
        [
            "docker",
            "--host",
            endpoint,
            "logs",
            f"--tail={TAIL_LINES}",
            "--timestamps",
            *(["--follow"] if follow else []),
            owned.id,
        ],
        env,
    )


async def bounded_lines(reader: asyncio.StreamReader) -> AsyncIterator[str]:
    output = bytearray()
    truncated = False
    while data := await reader.read(4096):
        fragments = data.split(b"\n")
        for index, fragment in enumerate(fragments):
            space = MAX_LINE_BYTES - len(output)
            output.extend(fragment[:space])
            truncated |= len(fragment) > space
            if index < len(fragments) - 1:
                yield output.decode("utf-8", errors="replace").rstrip("\r") + (
                    " …" if truncated else ""
                )
                output.clear()
                truncated = False
    if output:
        yield output.decode("utf-8", errors="replace").rstrip("\r") + (" …" if truncated else "")


async def stream_logs(command: list[str], env: dict[str, str] | None = None) -> AsyncGenerator[str]:
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=(
                asyncio.subprocess.STDOUT if command[0] == "docker" else asyncio.subprocess.DEVNULL
            ),
        )
    except FileNotFoundError:
        raise BrokerError("The required Kubernetes or Docker client is unavailable.") from None
    assert process.stdout is not None  # noqa: S101 - explicitly configured stdout pipe
    try:
        async for line in bounded_lines(process.stdout):
            yield line
        if await process.wait():
            raise BrokerError(
                "Could not read broker logs. Check the deployment and log permissions."
            )
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.communicate()
