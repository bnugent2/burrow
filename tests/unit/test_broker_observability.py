import asyncio

import httpx
import pytest

from burrow.broker.broker_logs import (
    MAX_LINE_BYTES,
    bounded_lines,
    docker_log_command,
    kubernetes_log_command,
)
from burrow.broker.client import BrokerError
from burrow.broker.prometheus import history
from burrow.core.config import Profile
from burrow.screens.monitoring import node_summary


def test_logs_use_saved_context_namespace_and_selected_pod():
    profile = Profile("Rabbit", kubeconfig="/tmp/kube", context="dev", namespace="mq")
    assert kubernetes_log_command(profile, "rabbit-0", follow=True, previous=False) == [
        "kubectl",
        "--kubeconfig",
        "/tmp/kube",
        "--context",
        "dev",
        "--namespace",
        "mq",
        "logs",
        "pod/rabbit-0",
        "--all-containers=true",
        "--timestamps=true",
        "--prefix=true",
        "--tail=200",
        "--follow=true",
    ]
    cmd = kubernetes_log_command(profile, "rabbit-0", follow=True, previous=True)
    assert "--previous=true" in cmd and "--follow=true" not in cmd
    with pytest.raises(ValueError):
        kubernetes_log_command(profile, "--help", follow=True, previous=False)


async def test_log_lines_are_bounded_and_keep_utf8_intact():
    reader = asyncio.StreamReader()
    reader.feed_data(b"a" * 4095 + "é\n".encode() + b"x" * (MAX_LINE_BYTES + 30) + b"\nlast")
    reader.feed_eof()
    lines = [line async for line in bounded_lines(reader)]
    assert lines[0].endswith("é")
    assert lines[1] == "x" * MAX_LINE_BYTES + " …"
    assert lines[2] == "last"


async def test_docker_logs_refuse_an_unmanaged_container(monkeypatch):
    async def endpoint():
        return "unix:///tmp/docker.sock"

    async def inspect(name, host):
        assert (name, host) == ("rabbit", "unix:///tmp/docker.sock")
        raise BrokerError("This container was created outside Burrow.")

    monkeypatch.setattr("burrow.broker.broker_logs.require_local_engine", endpoint)
    monkeypatch.setattr("burrow.broker.broker_logs.inspect_broker", inspect)
    with pytest.raises(BrokerError, match="outside Burrow"):
        await docker_log_command("rabbit", follow=True)


async def test_prometheus_query_uses_explicit_job_and_bounded_time_range(monkeypatch):
    client = httpx.AsyncClient

    def respond(request):
        assert request.url.path == "/metrics-store/api/v1/query_range"
        params = request.url.params
        assert (
            params["query"]
            == 'sum(rate(rabbitmq_global_messages_received_total{job="rabbit-dev"}[5m]))'
        )
        assert int(params["end"]) - int(params["start"]) == 3600
        assert params["step"] == "30"
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "matrix",
                    "result": [{"values": [[1, "4"], [2, "NaN"], [3, "5"]]}],
                },
            },
        )

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **opts: client(transport=httpx.MockTransport(respond), **opts)
    )
    assert await history(
        "https://metrics.example.test/metrics-store", "rabbit-dev", "publish", 3600
    ) == [(1, 4), (3, 5)]


def test_node_summary_distinguishes_alarms_and_unavailable_values():
    output = node_summary(
        [
            {"running": True, "mem_alarm": True, "disk_free_alarm": False, "disk_free": 1048576},
            {"running": False, "disk_free_alarm": True, "disk_free": 1024},
        ]
    )
    assert "Nodes running 1/2" in output
    assert "Memory alarms at least 1" in output
    assert "Disk alarms 1" in output
    assert "Lowest free disk 1.0 KiB" in output


async def test_closing_live_log_iterator_kills_and_reaps_client(monkeypatch):
    from contextlib import aclosing

    from burrow.broker.broker_logs import stream_logs

    class Process:
        def __init__(self):
            self.stdout = asyncio.StreamReader()
            self.stdout.feed_data(b"started\n")
            self.returncode = None
            self.reaped = False

        def kill(self):
            self.returncode = -9

        async def communicate(self):
            self.reaped = True

    process = Process()

    async def launch(*args, **kwargs):
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    async with aclosing(stream_logs(["kubectl", "logs", "pod/rabbit-0"])) as logs:
        assert await anext(logs) == "started"
    assert process.returncode == -9 and process.reaped
