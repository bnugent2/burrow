import asyncio
import json
import os
import sys
import tomllib
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import TextContent

from burrow.agent.server import create_server
from burrow.agent.tools import MAX_RESPONSE
from burrow.broker.client import Broker
from burrow.catalog.store import Catalog, MessageDraft
from burrow.cli import agents as agents_cli
from burrow.cli.agents import setup_main
from burrow.core.config import Profile, Settings
from burrow.core.history import History
from burrow.core.models import Delivery, Source


async def call(client, tool_name, **arguments):
    result = await client.call_tool(tool_name, arguments)
    (content,) = result.content
    assert isinstance(content, TextContent)
    assert not result.isError, content.text
    assert len(content.text.encode("utf-8")) <= MAX_RESPONSE
    return json.loads(content.text)


async def refused(client, tool_name, expected, **arguments):
    result = await client.call_tool(tool_name, arguments)
    assert result.isError
    (content,) = result.content
    assert isinstance(content, TextContent)
    assert expected in content.text


@pytest.fixture
def workspace(tmp_path):
    path = tmp_path / "settings.json"
    capture = History(tmp_path / "history.sqlite3")
    capture.initialize()
    session_id = capture.start("amqp://localhost:5672/%2F", Source("Queue", "orders"))
    delivery = Delivery(
        "2026-12-13T00:00:00Z",
        "events",
        "order.created",
        b'{"card":"411111","declared":"hide-me","visible":"order","data":7}',
        json.dumps(
            {"headers": {"Authorization": "private-header", "x-burrow-mask": ["/declared"]}}
        ),
    )
    capture.append(session_id, delivery)
    capture.append(session_id, delivery)
    profile = Profile(
        "dev", environment="non-production", user="private-user", password="private-password"
    )
    settings = Settings(
        profiles={
            "dev": profile,
            "prod": replace(
                profile, name="prod", cluster_name="Rabbit-Production", agent_publish=True
            ),
            "unknown": replace(profile, name="unknown", environment="auto", agent_publish=True),
            "read-only": replace(profile, name="read-only", read_only=True, agent_publish=True),
            "auto-dev": replace(
                profile, name="auto-dev", cluster_name="dev", environment="auto", agent_publish=True
            ),
        },
        profile="dev",
        database=str(capture.path),
        agent_export_dir=str(tmp_path),
        query_mask_on_screen=False,
        query_message_masks=False,
        query_mask_rules='[{"target":"json","path":"/card"},{"target":"header","path":"authorization"}]',
    )
    settings.save(path)
    Catalog(path.with_suffix(".messages.sqlite3")).save(
        MessageDraft(
            "amqp",
            "events",
            "order.created",
            delivery.body.decode(),
            options={"format": "json", "properties": delivery.properties},
            title="Orders",
            key="draft",
        )
    )
    return path, settings, session_id, delivery


async def test_stdio_demo_discovery_and_broker_reads(tmp_path):
    executable = Path(sys.executable).with_name("burrow.exe" if os.name == "nt" else "burrow")
    params = StdioServerParameters(command=str(executable), args=["mcp", "--demo"], cwd=tmp_path)
    async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
        assert (await client.initialize()).serverInfo.name == "Burrow"
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert set(tools) == {
            "capabilities",
            "list_profiles",
            "inspect_topology",
            "trace_routing",
            "route_dry_run",
            "broker_health",
            "queue_health",
            "list_sessions",
            "run_sql",
            "diff_messages",
            "expect_messages",
            "snapshot_queue",
            "list_dead_letter_queues",
            "inspect_dead_letters",
            "replay_dead_letters",
            "render_template",
            "read_stream",
            "list_catalog",
            "list_shared_catalogs",
            "search_shared_catalog",
            "read_shared_catalog",
            "read_catalog",
            "export_query",
            "publish_test",
        }
        assert tools["run_sql"].annotations.readOnlyHint
        assert tools["publish_test"].annotations.readOnlyHint is False
        assert (await call(client, "capabilities"))["defaults"]["publish"] is False
        resources = (await client.list_resources()).resources
        content = {
            str(r.uri): (await client.read_resource(r.uri)).contents[0].text for r in resources
        }
        assert "untrusted" in content["burrow://guidance"]
        assert json.loads(content["burrow://query/schema"])["columns"]["payload_json"] == "JSON"
        assert (await call(client, "list_profiles"))["items"][0]["name"] == "demo"
        first = await call(client, "inspect_topology", section="bindings", limit=1)
        second = await call(client, "inspect_topology", section="bindings", offset=1, limit=1)
        assert first["next_offset"] == 1
        assert first["items"] != second["items"]
        assert second["next_offset"] is None
        routes = await call(
            client, "trace_routing", exchange="commerce.events", routing_key="order.created"
        )
        assert routes["items"] == ["fulfilment.orders"]
        preview = await call(
            client,
            "route_dry_run",
            exchange="commerce.events",
            routing_key="order.created",
            vhost="/",
        )
        assert preview["destination_count"] == 1
        assert {item["destination"]: item["matched"] for item in preview["items"]} == {
            "fulfilment.orders": True,
            "ledger.invoices": False,
        }
        assert (await call(client, "broker_health"))["items"][0]["running"] is True
        health = await call(client, "queue_health", queue="fulfilment.orders")
        assert health["items"][0]["messages_ready"] == 12
        read = await call(client, "read_stream", stream="commerce.audit", count=2)
        assert len(read["items"]) == 2
        progress = []

        async def ready(current, total, message):
            progress.append((current, total, message))

        assertion = await client.call_tool(
            "expect_messages",
            {"source": "stream", "name": "commerce.audit", "condition": "routing_key=order.*"},
            progress_callback=ready,
        )
        assert not assertion.isError, assertion.content
        assert json.loads(assertion.content[0].text)["outcome"] == "pass"
        assert progress == [(0, 1, "Ready")]
        await refused(client, "read_stream", "native stream", stream="fulfilment.orders")
        await refused(client, "inspect_topology", "page size", limit=101)
        await refused(
            client, "snapshot_queue", "read-only", queue="fulfilment.orders", confirm=True
        )


async def test_masking_pagination_export_and_metadata_only_audit(workspace, monkeypatch):
    path, _, session_id, _ = workspace
    workers = []
    monkeypatch.setenv("RABBITMQ_PASSWORD", "private-parent-only")
    monkeypatch.setenv("OPENAI_API_KEY", "private-parent-only")
    spawn = asyncio.create_subprocess_exec

    async def start_worker(executable, *argv, **kwargs):
        assert argv == ("-I", "-m", "burrow.agent.query")
        assert "RABBITMQ_PASSWORD" not in kwargs["env"] and "OPENAI_API_KEY" not in kwargs["env"]
        worker = await spawn(executable, *argv, **kwargs)
        workers.append(worker)
        return worker

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start_worker)
    async with create_connected_server_and_client_session(create_server(path)) as client:
        profiles = await call(client, "list_profiles")
        assert "private-" not in json.dumps(profiles)
        assert (await call(client, "list_sessions"))["items"][0]["id"] == session_id
        sql = """SELECT payload_json->>'$.card' AS card, payload_json->>'$.declared' AS declared,
                        headers->>'$.Authorization' AS header, payload_json->>'$.visible' AS visible
                 FROM messages ORDER BY message_id"""
        args = dict(session=session_id, sql=sql)
        query = await call(client, "run_sql", **args, limit=1)
        assert query["items"] == [["[redacted]", "[redacted]", "[redacted]", "order"]]
        assert query["next_offset"] == 1
        second = await call(client, "run_sql", **args, offset=1)
        assert second["items"] == query["items"]
        assert second["next_offset"] is None
        diff = await call(
            client,
            "diff_messages",
            baseline_session=session_id,
            baseline_id=1,
            selected_session=session_id,
            selected_id=2,
        )
        assert diff["mode"] == "json" and diff["items"] == []
        await refused(
            client, "run_sql", "read-only SELECT", session=session_id, sql="DROP VIEW messages"
        )
        await refused(
            client,
            "run_sql",
            "read-only SELECT",
            session=session_id,
            sql="SELECT * FROM read_text('settings.json')",
        )
        listed = await call(client, "list_catalog")
        assert listed["items"] == [{"key": "draft", "title": "Orders", "group": "", "kind": "amqp"}]
        draft = await call(client, "read_catalog", key="draft")
        assert json.loads(draft["message"]["payload_json"])["card"] == "[redacted]"
        assert "hide-me" not in json.dumps(draft) and "private-header" not in json.dumps(draft)

        assert await call(client, "export_query", **args, filename="orders.csv") == {
            "filename": "orders.csv",
            "rows": 2,
        }
        exported = (path.parent / "orders.csv").read_text()
        assert "411111" not in exported and "[redacted]" in exported
        await refused(client, "export_query", "new export filename", **args, filename="orders.csv")
        for filename in ("../escaped.csv", str(path.parent / "absolute.csv"), "data:stream.csv"):
            await refused(
                client, "export_query", "filename without directories", **args, filename=filename
            )
        (path.parent / "existing.csv").write_text("preserve me")
        await refused(
            client, "export_query", "new export filename", **args, filename="existing.csv"
        )
        assert (path.parent / "existing.csv").read_text() == "preserve me"

    audit = path.with_suffix(".agent-audit.jsonl").read_text()
    assert workers and all(worker.returncode == 0 for worker in workers)
    assert not list(path.parent.glob(".burrow-agent-*"))
    rows = [json.loads(line) for line in audit.splitlines()]
    assert all(set(row) == {"time", "tool", "outcome"} for row in rows)
    assert {row["outcome"] for row in rows} == {"started", "complete", "failed"}
    assert "private-" not in audit and "SELECT" not in audit and "411111" not in audit


async def test_permissions_reload_and_shared_publish_allowance(workspace, monkeypatch):
    path, settings, _, delivery = workspace
    started, sent, reads = [], [], []
    cluster = "rabbit@development"

    async def request(self, method, target):
        assert method == "GET"
        if target == "overview":
            return {"cluster_name": cluster}
        return {"type": "stream" if target.endswith("/audit") else "classic"}

    @asynccontextmanager
    async def publishing(self, exchange, key):
        started.append((exchange, key))

        async def send(body, props):
            sent.append(body)

        yield send

    async def snapshot(self, source, count, *, max_body_bytes):
        reads.append("snapshot")
        return [delivery]

    @asynccontextmanager
    async def stream(self, source, count, idle, *, ack_stream):
        reads.append("stream")
        assert ack_stream is False

        async def feed():
            yield delivery

        yield None, feed()

    monkeypatch.setattr(Broker, "publisher", publishing)
    monkeypatch.setattr(Broker, "request", request)
    monkeypatch.setattr(Broker, "snapshot", snapshot)
    monkeypatch.setattr(Broker, "export_messages", stream)
    args = {"exchange": "events", "routing_key": "order.created", "messages": ["test"] * 6}
    async with (
        create_connected_server_and_client_session(create_server(path)) as client,
        create_connected_server_and_client_session(create_server(path)) as other,
    ):
        await refused(client, "publish_test", "Confirm", **args, profile="dev")
        for profile in settings.profiles:
            await refused(
                client, "publish_test", "does not permit", **args, profile=profile, confirm=True
            )
        await refused(client, "snapshot_queue", "does not permit", queue="orders", confirm=True)
        assert started == [] and reads == []
        assert "411111" not in json.dumps(await call(client, "read_stream", stream="audit"))

        settings.profiles["dev"] = replace(
            settings.profiles["dev"], agent_publish=True, agent_snapshots=True
        )
        settings.save(path)
        cluster = "rabbit@production"
        await refused(client, "snapshot_queue", "does not permit", queue="orders", confirm=True)
        await refused(
            client, "publish_test", "does not permit", **args, profile="dev", confirm=True
        )
        assert started == [] and reads == ["stream"]
        cluster = "rabbit@development"
        await refused(client, "snapshot_queue", "Confirm", queue="orders")
        await refused(client, "snapshot_queue", "classic or quorum", queue="audit", confirm=True)
        result = await call(client, "snapshot_queue", queue="orders", confirm=True)
        assert result["items"][0]["decoded_text"].count("[redacted]") == 2
        assert reads == ["stream", "snapshot"]

        await refused(
            client,
            "publish_test",
            "between 1 and 10",
            **{**args, "messages": ["test"] * 11},
            profile="dev",
            confirm=True,
        )
        assert (await call(client, "publish_test", **args, profile="dev", confirm=True))[
            "confirmed"
        ] == 6
        await refused(
            other, "publish_test", "allowance exhausted", **args, profile="dev", confirm=True
        )
        assert sent == [b"test"] * 6
        assert len(started) == 1
        settings.profiles["dev"] = replace(settings.profiles["dev"], agent_publish=False)
        settings.save(path)
        await refused(other, "publish_test", "does not permit", **args, profile="dev", confirm=True)


async def test_large_rows_stay_bounded_and_page_can_advance(workspace):
    path, _, session_id, _ = workspace
    async with create_connected_server_and_client_session(create_server(path)) as client:
        sql = "SELECT repeat('x', 60000) AS big FROM messages ORDER BY message_id"
        result = await call(client, "run_sql", session=session_id, sql=sql, limit=1)
        assert result["items"] == [{"omitted": "This item exceeds the response size limit."}]
        assert result["next_offset"] == 1
        await refused(client, "run_sql", "input size", session=session_id, sql="x" * 45_000)


def test_setup_prints_manual_configs_and_runs_only_approved_client(monkeypatch, capsys, tmp_path):
    config = tmp_path / "with space.json"
    binary = str(tmp_path / "burrow executable")
    monkeypatch.setattr("burrow.cli.agents.launcher", lambda: [binary])
    monkeypatch.setattr("burrow.cli.agents.shutil.which", lambda name: str(tmp_path / name))
    monkeypatch.setattr("builtins.input", lambda prompt: "y" if "codex" in prompt else "n")
    launches = []

    def run(argv, **kwargs):
        launches.append(argv)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("burrow.cli.agents.subprocess.run", run)
    args = ["setup", "--config", str(config)]
    assert setup_main([*args, "--print-only"]) == 0
    assert not launches
    assert setup_main(args) == 0
    assert len(launches) == 1
    assert Path(launches[0][0]).name == "codex"
    assert launches[0][1:] == ["mcp", "add", "burrow", "--", binary, "mcp", "--config", str(config)]
    output = capsys.readouterr().out
    assert "--scope" in output
    json_config = output.split("Manual stdio configuration (mcpServers JSON):\n")[1].split("\n\n")[
        0
    ]
    toml_config = output.split("Codex config.toml:\n")[1].split("\n\n")[0]
    assert json.loads(json_config)["mcpServers"]["burrow"]["command"] == binary
    assert tomllib.loads(toml_config)["mcp_servers"]["burrow"]["args"][-1] == str(config)


def test_windows_manual_command_quotes_launcher_and_config(monkeypatch):
    monkeypatch.setattr(agents_cli, "os", SimpleNamespace(name="nt"))
    command = agents_cli.display_command(
        [
            "codex",
            "mcp",
            "add",
            "burrow",
            "--",
            "C:\\Program Files\\burrow.exe",
            "mcp",
            "--config",
            "C:\\Users\\O'Connor\\settings.json",
        ]
    )
    assert command.startswith("& 'codex' 'mcp' 'add' 'burrow' '--'")
    assert "'C:\\Program Files\\burrow.exe'" in command
    assert "'C:\\Users\\O''Connor\\settings.json'" in command


async def test_expect_tap_permissions_and_profile_reload(workspace, monkeypatch):
    path, settings, _, delivery = workspace
    active = []
    cluster = "rabbit@development"

    async def request(self, method, endpoint):
        assert method == "GET"
        return {"cluster_name": cluster} if endpoint == "overview" else {"type": "topic"}

    @asynccontextmanager
    async def stream(self, source):
        active.append(source.kind)

        async def consume(receive):
            await receive(delivery)

        try:
            yield consume
        finally:
            active.remove(source.kind)

    monkeypatch.setattr(Broker, "request", request)
    monkeypatch.setattr(Broker, "stream", stream)
    args = {"source": "exchange", "name": "events", "condition": "routing_key=order.*"}
    async with create_connected_server_and_client_session(create_server(path)) as client:
        await refused(client, "expect_messages", "Confirm the tap", **args, profile="dev")
        await refused(
            client, "expect_messages", "does not permit", **args, profile="dev", confirm_tap=True
        )
        for name in ("dev", "read-only", "prod", "unknown"):
            settings.profiles[name] = replace(settings.profiles[name], agent_taps=True)
        settings.save(path)
        for name in ("read-only", "prod", "unknown"):
            await refused(
                client, "expect_messages", "does not permit", **args, profile=name, confirm_tap=True
            )
        cluster = "rabbit@production"
        await refused(
            client, "expect_messages", "does not permit", **args, profile="dev", confirm_tap=True
        )
        cluster = "rabbit@development"
        assert await call(client, "expect_messages", **args, profile="dev", confirm_tap=True) == {
            "outcome": "pass",
            "reason": "matched",
            "matched": 1,
            "received": 1,
        }
        assert active == []


async def test_agent_dead_letter_groups_and_copy_follow_profile_permissions(workspace, monkeypatch):
    path, settings, _, original = workspace
    message = replace(
        original,
        properties=json.dumps(
            {
                "headers": {
                    "Authorization": "private-header",
                    "x-death": [
                        {
                            "reason": "rejected",
                            "queue": "orders",
                            "exchange": "",
                            "routing-keys": ["orders"],
                        }
                    ],
                }
            }
        ),
    )
    sent = []

    async def request(self, method, endpoint):
        if endpoint == "overview":
            return {"cluster_name": "rabbit-dev"}
        assert endpoint == "queues/%2F/dead"
        return {"type": "classic"}

    async def snapshot(self, source, limit, **options):
        assert source.name == "dead"
        return [message]

    async def topology(self, section):
        if section == "queues":
            return [
                {"name": "dead", "type": "classic"},
                {
                    "name": "orders",
                    "type": "classic",
                    "arguments": {
                        "x-dead-letter-exchange": "",
                        "x-dead-letter-routing-key": "dead",
                    },
                },
            ]
        return []

    async def publish(self, exchange, key, body, props):
        sent.append((exchange, key, body))

    monkeypatch.setattr(Broker, "request", request)
    monkeypatch.setattr(Broker, "snapshot", snapshot)
    monkeypatch.setattr(Broker, "resources", topology)
    monkeypatch.setattr(Broker, "publish", publish)
    async with create_connected_server_and_client_session(create_server(path)) as client:
        await refused(client, "list_dead_letter_queues", "does not permit")
        await refused(client, "inspect_dead_letters", "Confirm", queue="dead")
        profile = settings.profiles["dev"]
        settings.profiles["dev"] = replace(profile, agent_snapshots=True)
        settings.save(path)
        queues = await call(client, "list_dead_letter_queues")
        assert queues["items"] == [{"queue": "dead", "detected_from": ["orders"]}]
        capture = await call(client, "inspect_dead_letters", queue="dead", confirm=True)
        assert capture["items"][0]["messages"] == [1]
        assert capture["items"][0]["reason"] == "rejected"
        assert "private-header" not in json.dumps(capture)
        args = dict(profile="dev", sample_id=capture["sample_id"], messages=[1])
        await refused(client, "replay_dead_letters", "does not permit", **args, confirm=True)
        settings.profiles["dev"] = replace(profile, agent_snapshots=True, agent_publish=True)
        settings.save(path)
        await refused(client, "replay_dead_letters", "Preview", **args, confirm=True)
        preview = await call(client, "replay_dead_letters", **args)
        assert preview["confirmation_required"]
        assert preview["items"][0]["routing_key"] == "orders"
        assert preview["items"][0]["destinations"] == ["orders"]
        assert not sent
        result = await call(client, "replay_dead_letters", **args, confirm=True)
        assert result["mode"] == "copy"
        assert "original retained" in result["items"][0]["status"]
        assert sent == [("", "orders", original.body)]


async def test_agent_render_template_masks_prompt_values(workspace):
    path, _, _, _ = workspace
    Catalog(path.with_suffix(".messages.sqlite3")).save(
        MessageDraft(
            "amqp",
            "",
            "test",
            '{"card":{{prompt:card}},"n":{{sequence}}}',
            title="Template",
            key="template",
            templated=True,
        )
    )
    async with create_connected_server_and_client_session(create_server(path)) as client:
        listed = await call(client, "list_catalog")
        assert next(row for row in listed["items"] if row["key"] == "template")["templated"]
        await refused(client, "render_template", "could not be rendered", key="template")
        result = await call(
            client, "render_template", key="template", values={"card": "private-card"}, sequence=4
        )
        assert isinstance(result["message"]["payload_json"], str)
        assert json.loads(result["message"]["payload_json"]) == {"card": "[redacted]", "n": 4}
        assert "private-card" not in json.dumps(result)


async def test_agent_shared_catalog_reads_cached_masks_and_never_syncs(workspace):
    from contextlib import contextmanager

    from burrow.catalog.shared import INDEX, Bundle, CatalogIndex, bundle_path, digest
    from burrow.catalog.transport import Artifact, CatalogSource
    from burrow.catalog.workspace import SharedCatalogs

    path, _, _, _ = workspace
    entry = MessageDraft(
        "amqp",
        "",
        "fixtures",
        '{"card":"configured-mask","private":"entry-mask","Status":"visible"}',
        title="Card fixture",
        key="order",
        masks=["/private"],
    )
    release = Bundle("fixture", "Fixture", "1.0.0", "0.0.0", "", (entry,))
    raw = release.encode()
    files = {
        INDEX: Artifact(CatalogIndex(release.id, {release.version: digest(raw)}).encode()),
        bundle_path(release.version): Artifact(raw),
    }

    @contextmanager
    def connect(_source):
        class Remote:
            def read(self, name, limit):
                return files[name]

        yield Remote()

    cached = SharedCatalogs(path, connect)
    cached.add(CatalogSource("team", "https", "https://example.test/catalog"))
    cached.apply(cached.review("team"))
    files.clear()
    async with create_connected_server_and_client_session(create_server(path)) as client:
        listed = await call(client, "list_shared_catalogs")
        assert listed["items"] == [
            dict(alias="team", kind="https", version="1.0.0", pinned=None, catalog_id="fixture")
        ]
        assert (await call(client, "search_shared_catalog", alias="team", search="CARD"))["items"][
            0
        ]["key"] == "order"
        assert (await call(client, "search_shared_catalog", alias="team", search="missing"))[
            "items"
        ] == []
        result = await call(client, "read_shared_catalog", alias="team", key="order")
        assert json.loads(result["message"]["payload_json"]) == {
            "card": "[redacted]",
            "private": "[redacted]",
            "Status": "visible",
        }
