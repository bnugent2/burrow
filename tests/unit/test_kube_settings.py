import asyncio

import pytest

from burrow.broker import kube
from burrow.core.config import Profile, Settings


def test_profiles_keep_passwords_private_and_environment_is_optional(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setenv("BURROW_PASSWORD", "from-environment")
    profile = Profile("Operations", user="operator", password_env="BURROW_PASSWORD")
    assert profile.broker().auth == ("operator", "from-environment")
    saved = Profile("Operations", user="operator", password="saved@password")
    config = Settings(profile="Operations", profiles={saved.name: saved})
    config.save(path)
    assert Settings.load(path) == config
    assert not path.stat().st_mode & 0o077
    assert "saved@password" not in repr(saved)
    assert "saved%40password@" in saved.broker().amqp


async def test_plato_flags_discovery_and_secret_lookup(monkeypatch):
    calls = []

    async def kubectl(*args, kubeconfig=""):
        calls.append((args, kubeconfig))
        if "services" in args:
            return '{"items":[{"metadata":{"name":"rabbit","namespace":"ops"},"spec":{"ports":[{"port":5672},{"port":15672}]}}]}'
        return '{"data":{"user":"YWxpY2U=","pass":"c2VjcmV0"}}'

    monkeypatch.setattr(kube, "kubectl", kubectl)
    assert kube.plato_command("ops-prod") == ["plato", "cluster", "select", "ops-prod"]
    for ecosystem in ("lz1", "lz2"):
        assert kube.plato_command("ops-prod", ecosystem)[-2:] == ["ops-prod", f"--{ecosystem}"]
    assert kube.tmx_cluster_command("ops-prod") == ["tmx-cluster", "select", "ops-prod"]
    for selector in (kube.plato_command, kube.tmx_cluster_command):
        with pytest.raises(ValueError, match="cluster name"):
            selector("")
    profile = Profile(
        "Ops",
        context="cluster",
        namespace="ops",
        kubeconfig="/tmp/ops-config",
        secret="rabbit-auth",
        username_key="user",
        password_key="pass",
    )
    assert await kube.services("cluster", "", profile.kubeconfig) == [
        kube.Service("ops", "svc/rabbit", "5672", "15672")
    ]
    assert await kube.secret_credentials(profile) == ("alice", "secret")
    assert "--all-namespaces" in calls[0][0]
    assert calls[1][0][-1] == "rabbit-auth"
    assert all(path == profile.kubeconfig for _, path in calls)


async def test_tunnel_uses_ephemeral_loopback_ports_and_terminates(monkeypatch):
    commands = []
    processes = []

    class Process:
        def __init__(self, port):
            self.returncode = None
            self.stdout = asyncio.StreamReader()
            self.stdout.feed_data(f"Forwarding from 127.0.0.1:{port} -> 5672\n".encode())

        def terminate(self):
            self.returncode = 0
            self.stdout.feed_eof()

        async def wait(self):
            return self.returncode

    async def spawn(*args, **kwargs):
        commands.append(args)
        process = Process(14000 + len(commands))
        processes.append(process)
        return process

    async def probe(self, method, path):
        assert (method, path) == ("GET", "overview")

    monkeypatch.setattr(kube.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr("burrow.broker.client.Broker.request", probe)

    profile = Profile("Ops", context="cluster", namespace="ops", amqp_resource="svc/rabbit")
    tunnel = kube.Tunnel()
    broker = await tunnel.connect(profile)
    assert broker.management == "http://127.0.0.1:14002"
    assert "127.0.0.1:14001" in broker.amqp and "14001" not in broker.identity
    assert commands[0][-5:] == ("port-forward", "--address", "127.0.0.1", "svc/rabbit", ":5672")
    assert commands[1][-1] == ":15672"
    await tunnel.close()
    assert all(process.returncode == 0 for process in processes)
