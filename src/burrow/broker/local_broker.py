"""Provision RabbitMQ on a local Docker engine."""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import socket
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from burrow.broker.client import Broker, BrokerError
from burrow.core.config import Profile

DEFAULT_NAME = "burrow-rabbitmq"
DEFAULT_IMAGE = "rabbitmq:4.4-management"
OWNER_LABEL = "io.burrow.rabbitmq"
PLUGINS = "[rabbitmq_management,rabbitmq_stream,rabbitmq_stream_management].\n"


def validate_name(name: str) -> None:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}", name):
        raise ValueError("Use 1–63 letters, digits or hyphens for the broker name.")


@dataclass(frozen=True)
class LocalBrokerSpec:
    name: str = DEFAULT_NAME
    image: str = DEFAULT_IMAGE
    amqp: int = 5672
    management: int = 15672
    stream: int = 5552
    user: str = "burrow"
    password: str = field(default="", repr=False)
    vhost: str = "/"

    def validate(self) -> None:
        validate_name(self.name)
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/@-]{0,254}", self.image):
            raise ValueError("Enter a valid Docker RabbitMQ image reference.")
        ports = (self.amqp, self.management, self.stream)
        if len(set(ports)) != 3 or any(not 1 <= port <= 65535 for port in ports):
            raise ValueError("Use three different host ports between 1 and 65535.")
        if (
            not self.user
            or self.user == "guest"
            or not self.vhost
            or any(
                not value.isprintable() or len(value.encode("utf-8")) > 255
                for value in (self.user, self.vhost)
            )
            or (
                self.password
                and (not self.password.isprintable() or len(self.password.encode("utf-8")) > 255)
            )
        ):
            raise ValueError(
                "Enter a non-guest username, a virtual host and an optional printable password."
            )

    def profile(self, password: str) -> Profile:
        return Profile(
            self.name,
            management=f"http://127.0.0.1:{self.management}",
            amqp=f"amqp://127.0.0.1:{self.amqp}/{quote(self.vhost, safe='')}",
            user=self.user,
            password=password,
            docker_container=self.name,
        )


async def docker(
    *args: str, env: dict[str, str] | None = None, timeout: int = 20, endpoint: str = ""
) -> str:
    options: list[str] = []
    if endpoint:
        options = ["--host", endpoint]
        env = dict(os.environ if env is None else env)
        for key in ("DOCKER_HOST", "DOCKER_CONTEXT"):
            env.pop(key, None)
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker",
            *options,
            *args,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        raise BrokerError(
            "Install Docker and start its engine to provision a local broker."
        ) from None
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        raise BrokerError(
            f"Docker {args[0]} timed out. Check Docker and try Status before retrying."
        ) from None
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    if proc.returncode:
        failure = err.decode("utf-8", errors="replace").casefold()
        if any(
            text in failure
            for text in (
                "cannot connect",
                "error during connect",
                "permission denied",
                "daemon is not running",
            )
        ):
            raise BrokerError(
                "Cannot reach Docker. Start Docker Desktop or check your engine permissions."
            )
        if any(text in failure for text in ("already allocated", "address already in use")):
            raise BrokerError(
                "A configured host port is in use. Use Status to check the broker before retrying."
            )
        if "already in use by container" in failure:
            raise BrokerError(
                "That container name is already in use. Choose another name or use its lifecycle controls."
            )
        if "no such" in failure:
            raise BrokerError("Docker could not find that local broker.")
        raise BrokerError(
            f"Docker {args[0]} failed. Check the image, Docker settings and permissions."
        )
    return out.decode("utf-8", errors="replace").strip()


async def require_local_engine() -> str:
    # An explicit DOCKER_CONTEXT takes precedence over DOCKER_HOST.
    host = os.environ.get("DOCKER_HOST", "") if not os.environ.get("DOCKER_CONTEXT") else ""
    if not host:
        host = await docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not host.startswith(("unix://", "npipe://")):
        raise BrokerError(
            "Select a local Docker context using a Unix socket or Windows named pipe."
        )
    return host


@dataclass(frozen=True)
class LocalStatus:
    id: str
    state: str
    stream_port: int | None


async def inspect_broker(name: str, endpoint: str) -> LocalStatus:
    validate_name(name)
    raw = await docker(
        "inspect",
        "--type",
        "container",
        "--format",
        "{{json .Id}}\t{{json .Config.Labels}}\t{{json .State.Status}}\t{{json .HostConfig.PortBindings}}",
        name,
        endpoint=endpoint,
    )
    try:
        id_, labels, state, ports = (json.loads(item) for item in raw.split("\t"))
        if (labels or {}).get(OWNER_LABEL) != name:
            raise BrokerError(
                "This container was created outside Burrow. Its lifecycle stays in Docker."
            )
        binding = (ports or {}).get("5552/tcp") or []
        return LocalStatus(id_, state, int(binding[0]["HostPort"]) if binding else None)
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        raise BrokerError("Docker returned unexpected container information.") from exc


@asynccontextmanager
async def prepare_broker(spec: LocalBrokerSpec, report: Callable[[str], None] = lambda text: None):
    spec.validate()
    endpoint = await require_local_engine()
    for port in (spec.amqp, spec.management, spec.stream):
        with socket.socket() as listener:
            try:
                listener.bind(("127.0.0.1", port))
            except OSError:
                raise BrokerError(
                    f"Host port {port} is unavailable. Choose another port."
                ) from None
    password = spec.password or secrets.token_urlsafe(24)
    profile = spec.profile(password)
    with TemporaryDirectory(prefix="burrow-rabbitmq-") as directory:
        root = Path(directory)
        config = root / "30-burrow.conf"
        plugins = root / "enabled_plugins"
        config.write_text(
            f"stream.advertised_host = 127.0.0.1\nstream.advertised_port = {spec.stream}\n",
            encoding="ascii",
        )
        plugins.write_text(PLUGINS, encoding="ascii")
        volume = f"{spec.name}-data-{secrets.token_hex(4)}"
        report("Creating the broker. Docker may need to pull the image…")
        container = await docker(
            "create",
            "--name",
            spec.name,
            "--hostname",
            spec.name.lower(),
            "--label",
            f"{OWNER_LABEL}={spec.name}",
            "--mount",
            f"type=volume,source={volume},target=/var/lib/rabbitmq",
            "--publish",
            f"127.0.0.1:{spec.amqp}:5672",
            "--publish",
            f"127.0.0.1:{spec.management}:15672",
            "--publish",
            f"127.0.0.1:{spec.stream}:5552",
            "--env",
            "RABBITMQ_DEFAULT_USER",
            "--env",
            "RABBITMQ_DEFAULT_PASS",
            "--env",
            "RABBITMQ_DEFAULT_VHOST",
            spec.image,
            env={
                **os.environ,
                "RABBITMQ_DEFAULT_USER": spec.user,
                "RABBITMQ_DEFAULT_PASS": password,
                "RABBITMQ_DEFAULT_VHOST": spec.vhost,
            },
            timeout=300,
            endpoint=endpoint,
        )
        try:
            await docker(
                "cp",
                str(config),
                f"{container}:/etc/rabbitmq/conf.d/30-burrow.conf",
                endpoint=endpoint,
            )
            await docker(
                "cp", str(plugins), f"{container}:/etc/rabbitmq/enabled_plugins", endpoint=endpoint
            )
            yield profile
        except BrokerError, OSError, ValueError, asyncio.CancelledError:
            # Roll back only objects created by this attempt, before RabbitMQ starts.
            with suppress(BrokerError):
                await docker("rm", container, endpoint=endpoint)
                await docker("volume", "rm", volume, endpoint=endpoint)
            raise


async def wait_ready(profile: Profile) -> Broker:
    broker = profile.broker()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 60
    while loop.time() < deadline:
        try:
            await broker.request("GET", "health/checks/port-listener/5672")
            await broker.request("GET", "health/checks/port-listener/5552")
        except BrokerError as exc:
            if any(code in str(exc) for code in ("HTTP 401", "HTTP 403", "HTTP 404")):
                raise
        else:
            return broker
        await asyncio.sleep(0.75)
    raise BrokerError(
        "RabbitMQ did not become ready. Check Status and the container logs in Docker."
    )


async def lifecycle(name: str, action: str) -> LocalStatus:
    if action not in {"start", "stop", "restart", "status"}:
        raise ValueError("Choose Start, Stop, Restart or Status.")
    endpoint = await require_local_engine()
    status = await inspect_broker(name, endpoint)
    if action != "status":
        await docker(action, status.id, timeout=45, endpoint=endpoint)
        return await inspect_broker(name, endpoint)
    return status
