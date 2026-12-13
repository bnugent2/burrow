from __future__ import annotations

import asyncio
import base64
import binascii
import json
import re
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from burrow.broker.client import BrokerError
from burrow.core.config import Profile

FORWARDED = re.compile(rb"^Forwarding from 127\.0\.0\.1:(\d+) -> ")


def cluster_argument(name: str) -> str:
    name = name.strip()
    if not name or name.startswith("-") or not name.isprintable():
        raise ValueError("Enter a cluster name before running the selector.")
    return name


def plato_command(cluster: str, ecosystem: str = "") -> list[str]:
    if ecosystem not in ("", "lz1", "lz2"):
        raise ValueError("Choose a supported Plato ecosystem.")
    return [
        "plato",
        "cluster",
        "select",
        cluster_argument(cluster),
        *([f"--{ecosystem}"] if ecosystem else []),
    ]


def tmx_cluster_command(cluster: str) -> list[str]:
    return ["tmx-cluster", "select", cluster_argument(cluster)]


def kubeconfig_args(path: str) -> list[str]:
    return ["--kubeconfig", str(Path(path).expanduser())] if path else []


async def kubectl(*args: str, kubeconfig: str = "") -> str:
    try:
        process = await asyncio.create_subprocess_exec(
            "kubectl",
            *kubeconfig_args(kubeconfig),
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        raise BrokerError("Install kubectl to use Kubernetes connections.") from None
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), 15)
    except TimeoutError:
        raise BrokerError("kubectl timed out. Check your context and credentials.") from None
    finally:
        if process.returncode is None:
            process.kill()
            await process.communicate()
    if process.returncode:
        raise BrokerError("kubectl failed. Check the context, namespace and permissions.")
    return stdout.decode()


@dataclass(frozen=True)
class Service:
    namespace: str
    resource: str
    amqp: str
    management: str
    amqps: str = ""
    https: str = ""


async def services(context: str, namespace: str, kubeconfig: str = "") -> list[Service]:
    where = ["--namespace", namespace] if namespace else ["--all-namespaces"]
    raw = await kubectl(
        "--context", context, "get", "services", *where, "-o", "json", kubeconfig=kubeconfig
    )
    result = []
    for item in json.loads(raw)["items"]:
        metadata = item["metadata"]
        ports = item["spec"].get("ports") or []
        amqp = next(
            (
                str(p["port"])
                for p in ports
                if p["port"] == 5672 or p.get("name") in {"amqp", "rabbitmq"}
            ),
            "",
        )
        management = next(
            (
                str(p["port"])
                for p in ports
                if p["port"] == 15672
                or p.get("name") in {"management", "http-management", "rabbitmq-management"}
            ),
            "",
        )
        amqps = next(
            (
                str(p["port"])
                for p in ports
                if p["port"] == 5671 or p.get("name") in {"amqps", "amqp-tls"}
            ),
            "",
        )
        https = next(
            (
                str(p["port"])
                for p in ports
                if p["port"] == 15671 or p.get("name") in {"https", "management-tls"}
            ),
            "",
        )
        if amqp or management or amqps or https:
            result.append(
                Service(
                    metadata["namespace"], f"svc/{metadata['name']}", amqp, management, amqps, https
                )
            )
    return sorted(result, key=lambda item: (item.namespace, item.resource))


async def secret_credentials(profile: Profile) -> tuple[str, str] | None:
    if not profile.secret:
        return None
    data = await kubectl(
        "--context",
        profile.context,
        "--namespace",
        profile.namespace,
        "get",
        "secret",
        "--output",
        "json",
        "--",
        profile.secret,
        kubeconfig=profile.kubeconfig,
    )
    try:
        fields = json.loads(data)["data"]
        values = tuple(
            base64.b64decode(fields[key], validate=True).decode()
            for key in (profile.username_key, profile.password_key)
        )
        return values[0], values[1]
    except KeyError, ValueError, binascii.Error, TypeError:
        raise BrokerError(
            "The Secret must contain both configured credentials as UTF-8 text."
        ) from None


@dataclass(frozen=True)
class PodStatus:
    name: str
    state: str
    ready: str
    restarts: int
    node: str
    cpu: str = "—"
    memory: str = "—"


def workload_selector(selector: dict) -> str:
    terms = [f"{key}={value}" for key, value in selector.get("matchLabels", {}).items()]
    for rule in selector.get("matchExpressions", []):
        key, operator = rule["key"], rule["operator"]
        if operator in {"In", "NotIn"}:
            terms.append(f"{key} {operator.lower()} ({','.join(rule['values'])})")
        elif operator == "Exists":
            terms.append(key)
        elif operator == "DoesNotExist":
            terms.append(f"!{key}")
    return ",".join(terms)


async def rabbitmq_pods(profile: Profile) -> tuple[list[PodStatus], str]:
    run = partial(
        kubectl,
        "--context",
        profile.context,
        "--namespace",
        profile.namespace,
        kubeconfig=profile.kubeconfig,
    )
    resource = profile.amqp_resource
    kind, _, name = resource.partition("/")
    if kind == "pod":
        pod_args = ("--field-selector", f"metadata.name={name}")
        metrics_args = (name,)
    else:
        spec = json.loads(await run("get", resource, "-o", "json"))["spec"]
        selector = spec.get("selector") or {}
        match = (
            ",".join(f"{key}={value}" for key, value in selector.items())
            if kind in {"svc", "service"}
            else workload_selector(selector)
        )
        if not match:
            raise BrokerError("The RabbitMQ resource has no pod selector.")
        pod_args = metrics_args = ("--selector", match)

    raw, metrics = await asyncio.gather(
        run("get", "pods", *pod_args, "-o", "json"),
        run("top", "pod", *metrics_args, "--no-headers"),
        return_exceptions=True,
    )
    if isinstance(raw, BaseException):
        raise raw
    usage = {}
    if isinstance(metrics, str):
        for line in metrics.splitlines():
            fields = line.split()
            if len(fields) == 3:
                usage[fields[0]] = (fields[1], fields[2])

    pods = []
    for item in json.loads(raw)["items"]:
        metadata, spec, status = item["metadata"], item["spec"], item.get("status") or {}
        containers = status.get("containerStatuses") or []
        all_status = [*(status.get("initContainerStatuses") or []), *containers]
        reason = next(
            (
                reason
                for container in all_status
                if (reason := container.get("state", {}).get("waiting", {}).get("reason"))
            ),
            "",
        )
        state = (
            "Terminating"
            if metadata.get("deletionTimestamp")
            else reason or status.get("reason") or status.get("phase", "Unknown")
        )
        name = metadata["name"]
        pods.append(
            PodStatus(
                name,
                state,
                f"{sum(bool(container.get('ready')) for container in containers)}"
                f"/{len(spec.get('containers', []))}",
                sum(container.get("restartCount", 0) for container in all_status),
                spec.get("nodeName", "—"),
                *usage.get(name, ("—", "—")),
            )
        )
    hint = ""
    if pods and not usage:
        hint = "CPU and memory metrics unavailable. Check Metrics API access and pod age."
    return sorted(pods, key=lambda pod: pod.name), hint


class Tunnel:
    def __init__(self) -> None:
        self.processes: list[asyncio.subprocess.Process] = []
        self.drains: list[asyncio.Task] = []
        self.profile: Profile | None = None

    async def forward(self, profile: Profile, resource: str, remote: str, local: int = 0) -> int:
        if not re.fullmatch(
            r"(svc|service|pod|deploy|deployment|sts|statefulset)/[a-z0-9][a-z0-9.-]*", resource
        ):
            raise BrokerError("Use a Kubernetes resource such as svc/rabbitmq or pod/rabbitmq-0.")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", remote):
            raise BrokerError("Enter a numeric or named remote port.")
        if not 0 <= local <= 65535:
            raise BrokerError("Local port must be between 0 (automatic) and 65535.")
        try:
            proc = await asyncio.create_subprocess_exec(
                "kubectl",
                *kubeconfig_args(profile.kubeconfig),
                "--context",
                profile.context,
                "--namespace",
                profile.namespace,
                "port-forward",
                "--address",
                "127.0.0.1",
                resource,
                f"{local or ''}:{remote}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except FileNotFoundError:
            raise BrokerError("Install kubectl to use Kubernetes connections.") from None
        self.processes.append(proc)
        stdout = proc.stdout
        assert stdout is not None  # noqa: S101 - stdout was opened with PIPE

        async def wait_port() -> int:
            while line := await stdout.readline():
                if match := FORWARDED.match(line):
                    return int(match[1])
            raise BrokerError("Port forwarding exited before it became ready.")

        try:
            port = await asyncio.wait_for(wait_port(), 20)
        except TimeoutError:
            raise BrokerError(
                "Port forwarding timed out. Check the resource and remote port."
            ) from None

        async def drain() -> None:
            while await stdout.readline():
                pass

        self.drains.append(asyncio.create_task(drain()))
        return port

    async def open_ports(
        self,
        profile: Profile,
        mode: str = "both",
        *,
        amqp_local: int = 0,
        management_local: int = 0,
    ) -> dict[str, int]:
        if not profile.context.strip() or not profile.namespace.strip():
            raise BrokerError("Choose a context and namespace before connecting.")
        if mode not in {"amqp", "management", "both"}:
            raise BrokerError("Select AMQP, Management, or both.")
        ports = {}
        try:
            if mode in {"amqp", "both"}:
                ports["amqp"] = await self.forward(
                    profile, profile.amqp_resource, profile.amqp_port, amqp_local
                )
            if mode in {"management", "both"}:
                ports["management"] = await self.forward(
                    profile,
                    profile.management_resource or profile.amqp_resource,
                    profile.management_port,
                    management_local,
                )
            self.profile = profile
            return ports
        except BaseException:
            await self.close()
            raise

    async def wait(self) -> None:
        if self.processes:
            watches = [asyncio.create_task(proc.wait()) for proc in self.processes]
            try:
                await asyncio.wait(watches, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for watch in watches:
                    watch.cancel()
                await asyncio.gather(*watches, return_exceptions=True)

    async def connect(self, profile: Profile):
        try:
            ports = await self.open_ports(profile)
            credentials = await secret_credentials(profile)
            broker = profile.broker(
                amqp_port=ports["amqp"],
                management_port=ports["management"],
                credentials=credentials,
            )
            await broker.request("GET", "overview")
            self.profile = profile
            return broker
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        for proc in self.processes:
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 3)
                except TimeoutError:
                    with suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
        for drain in self.drains:
            drain.cancel()
        await asyncio.gather(*self.drains, return_exceptions=True)
        self.processes.clear()
        self.drains.clear()
        self.profile = None


async def service_endpoints(profile: Profile, resource: str) -> str:
    kind, _, name = resource.partition("/")
    if kind not in {"svc", "service"}:
        return ""
    raw = await kubectl(
        "--context",
        profile.context,
        "--namespace",
        profile.namespace,
        "get",
        "endpointslices",
        "-l",
        f"kubernetes.io/service-name={name}",
        "-o",
        "json",
        kubeconfig=profile.kubeconfig,
    )
    entries = [
        endpoint.get("conditions") or {}
        for item in json.loads(raw)["items"]
        for endpoint in item.get("endpoints", [])
    ]
    ready = sum(info.get("ready") is not False and not info.get("terminating") for info in entries)
    terminating = sum(bool(info.get("terminating")) for info in entries)
    return f"{resource}: {ready}/{len(entries)} ready endpoints, {terminating} terminating"
