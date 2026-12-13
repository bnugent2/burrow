"""Bounded operations for the local MCP workspace."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import sqlite3
import sys
import tempfile
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable
from contextlib import AsyncExitStack, asynccontextmanager, closing, suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from time import monotonic, time
from typing import Any
from uuid import uuid4

from burrow.broker.client import Broker, BrokerError, DemoBroker, segment
from burrow.broker.kube import Tunnel
from burrow.catalog.store import Catalog, MessageDraft
from burrow.catalog.workspace import SharedCatalogs, masked_entry
from burrow.core.amqp_payload import prepare_body
from burrow.core.config import Profile, Settings
from burrow.core.expect import Assertion, run_assertion
from burrow.core.history import History
from burrow.core.models import Delivery, Source, capture_time
from burrow.dead_letters import core as dead_letters
from burrow.publish.templates import PayloadTemplate
from burrow.query.engine import QueryMessage, project, saved_message
from burrow.query.export import json_value
from burrow.routing.core import dry_run, load_snapshot, trace
from burrow.ui.message_diff import DEFAULT_IGNORED, message_diff

MAX_RESPONSE = 48 * 1024
MAX_PAGE = 100
MAX_INPUT = 40 * 1024
MAX_READ = 100
MAX_CAPTURE_BYTES = 8 * 1024 * 1024
MAX_SESSION_ROWS = 10_000
MAX_QUERY_ROWS = 1_000
PUBLISH_LIMIT = 10
PUBLISH_WINDOW = 60
QUEUE_FIELDS = ("name", "type", "state", "messages_ready", "messages_unacknowledged", "consumers")


class AgentError(ValueError):
    pass


def encode(value: Any) -> str:
    return json.dumps(json_value(value), default=str, separators=(",", ":"))


def page(rows: Iterable[Any], limit: int, offset: int = 0, **metadata: Any) -> dict[str, Any]:
    result = {**metadata, "items": [], "next_offset": None}
    remaining = MAX_RESPONSE - len(encode(result)) - 128
    iterator = iter(rows)
    items: list[Any] = result["items"]
    for row in iterator:
        if len(items) == limit:
            result["next_offset"] = offset + len(items)
            break
        size = len(encode(row))
        if size + 1 > remaining:
            if items:
                result["next_offset"] = offset + len(items)
                break
            row = {"omitted": "This item exceeds the response size limit."}
            size = len(encode(row))
        items.append(row)
        remaining -= size + 1
    return result


def check_page(limit: int, offset: int) -> None:
    if not 1 <= limit <= MAX_PAGE or not 0 <= offset <= 1_000_000:
        raise AgentError(f"Use a page size from 1 to {MAX_PAGE} and a valid offset.")


def fields(data: dict, names: Iterable[str]) -> dict:
    # Project only scalar fields explicitly selected for agents.
    return {
        name: data[name]
        for name in names
        if name in data and type(data[name]) in {str, int, float, bool, type(None)}
    }


def audit(path: Path, tool: str, outcome: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as log:
        log.write(json.dumps({"time": capture_time(), "tool": tool, "outcome": outcome}) + "\n")


def reserve_publish(path: Path, target: str, count: int) -> None:
    """Share the rolling allowance across local clients using this settings file."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS publishes (target TEXT, at REAL, count INTEGER)")
        now = time()
        db.execute("DELETE FROM publishes WHERE at <= ?", (now - PUBLISH_WINDOW,))
        (used,) = db.execute(
            "SELECT coalesce(sum(count), 0) FROM publishes WHERE target = ?", (target,)
        ).fetchone()
        if used + count > PUBLISH_LIMIT:
            raise AgentError(f"Publish allowance exhausted ({PUBLISH_LIMIT} messages per minute).")
        db.execute("INSERT INTO publishes VALUES (?, ?, ?)", (target, now, count))


def capture_size(delivery: Delivery) -> int:
    return len(delivery.body) + len(delivery.properties.encode("utf-8")) + 1024


class AgentWorkspace:
    def __init__(self, path: Path, settings: Settings, *, demo: bool = False) -> None:
        self.path = path
        self.settings = settings
        self.demo = demo
        self.rules = settings.mask_rules()

    def profile(self, name: str | None) -> Profile:
        selected = name if name is not None else self.settings.profile
        if selected not in self.settings.profiles:
            raise AgentError("Choose a saved profile or set a default profile.")
        return self.settings.profiles[selected]

    @asynccontextmanager
    async def broker(
        self, name: str | None, action: str = "read"
    ) -> AsyncGenerator[Broker | DemoBroker]:
        if self.demo:
            if name not in (None, "demo") or action != "read":
                raise AgentError("Demo mode only allows read-only demo broker operations.")
            yield DemoBroker()
            return

        profile = self.profile(name)
        direct = profile.broker()
        use_tunnel = bool(profile.context and profile.amqp_resource)
        if use_tunnel and "prod" not in direct.cluster_hint.casefold():
            direct.cluster_hint = profile.context
        if action != "read":
            # Resolve restrictions before opening a tunnel, and repeat the risk check after.
            allowed = {
                "publish": profile.agent_publish,
                "replay": profile.agent_publish and profile.agent_snapshots,
                "snapshot": profile.agent_snapshots,
                "tap": profile.agent_taps,
            }[action]
            if (
                profile.read_only
                or not allowed
                or direct.production_risk
                or "prod" in profile.context.casefold()
                or (action in {"publish", "replay"} and profile.environment != "non-production")
            ):
                raise AgentError("The selected profile does not permit this broker operation.")
        async with AsyncExitStack() as stack:
            broker = direct
            if use_tunnel:
                tunnel = Tunnel()
                stack.push_async_callback(tunnel.close)
                broker = await tunnel.connect(profile)
            if action != "read":
                overview = await broker.request("GET", "overview")
                cluster = overview.get("cluster_name", "")
                if (
                    not isinstance(cluster, str)
                    or "prod" in cluster.casefold()
                    or broker.production_risk
                ):
                    raise AgentError("The selected profile does not permit this broker operation.")
            yield broker

    def profiles(self, limit: int, offset: int) -> dict:
        if self.demo:
            entries = [{"name": "demo", "default": True, "read_only": True}]
        else:
            entries = [
                {
                    "name": name,
                    "default": name == self.settings.profile,
                    "environment": profile.environment,
                    "read_only": profile.read_only,
                    "agent_snapshots": profile.agent_snapshots,
                    "agent_publish": profile.agent_publish,
                    "agent_taps": profile.agent_taps,
                }
                for name, profile in sorted(self.settings.profiles.items())
            ]
        return page(entries[offset:], limit, offset)

    async def topology(self, profile: str | None, section: str, limit: int, offset: int) -> dict:
        if section not in {"exchanges", "queues", "bindings"}:
            raise AgentError("Choose exchanges, queues or bindings.")
        async with self.broker(profile) as broker:
            if isinstance(broker, DemoBroker):
                data = (await load_snapshot(broker))[section]
            else:
                data = await broker.resources(section)
        allowed = (
            ("source", "destination", "destination_type", "routing_key")
            if section == "bindings"
            else ("name", "type", "durable", "auto_delete", "internal", "exclusive")
        )
        data.sort(key=lambda row: tuple(str(row.get(key, "")) for key in allowed))
        return page((fields(row, allowed) for row in data[offset:]), limit, offset)

    async def routes(
        self, profile: str | None, exchange: str, key: str, headers: dict, limit: int, offset: int
    ) -> dict:
        async with self.broker(profile) as broker:
            snapshot = await load_snapshot(broker)
        queues, notes = await asyncio.to_thread(trace, snapshot, exchange, key, headers)
        return page(queues[offset:], limit, offset, notes=[note[:280] for note in notes[:12]])

    async def route_preview(
        self,
        profile: str | None,
        vhost: str | None,
        exchange: str,
        key: str,
        headers: dict,
        section: str,
        limit: int,
        offset: int,
    ) -> dict:
        async with self.broker(profile) as broker:
            snapshot = await load_snapshot(broker, vhost)
        result = await asyncio.to_thread(dry_run, snapshot, exchange, key, headers)
        rows = (
            result.destinations[offset:]
            if section == "destinations"
            else [asdict(binding) for binding in result.bindings[offset:]]
        )
        return page(
            rows,
            limit,
            offset,
            vhost=snapshot["vhost"],
            destination_count=len(result.destinations),
            notes=[note[:280] for note in result.notes[:12]],
        )

    async def broker_health(self, profile: str | None, limit: int, offset: int) -> dict:
        async with self.broker(profile) as broker:
            if isinstance(broker, DemoBroker):
                return page([{"name": "demo", "running": True}][offset:], limit, offset)
            overview, nodes = await asyncio.gather(
                broker.request("GET", "overview"), broker.request("GET", "nodes")
            )
        summary = fields(overview, ("rabbitmq_version",))
        summary["queues"] = fields(
            overview.get("queue_totals") or {},
            ("messages", "messages_ready", "messages_unacknowledged"),
        )
        nodes.sort(key=lambda row: row.get("name", ""))
        health = ("name", "running", "mem_alarm", "disk_free_alarm", "mem_used", "disk_free")
        return page(
            (fields(node, health) for node in nodes[offset:]), limit, offset, overview=summary
        )

    async def expect(
        self, profile: str | None, request: Assertion, ready: Callable[[], Awaitable[None]]
    ) -> dict:
        try:
            request.validate(max_timeout=30)
            async with self.broker(
                profile, "tap" if request.kind == "Exchange" else "read"
            ) as broker:
                return asdict(await run_assertion(broker, request, self.rules, ready=ready))
        except ValueError as exc:
            raise AgentError(str(exc)) from None

    async def queue_health(
        self, profile: str | None, queue: str | None, limit: int, offset: int
    ) -> dict:
        async with self.broker(profile) as broker:
            if isinstance(broker, DemoBroker):
                rows = [
                    dict(
                        name=s.name,
                        type=s.exchange_type,
                        messages_ready=s.ready,
                        consumers=s.consumers,
                    )
                    for s in await broker.topology()
                    if s.kind != "Exchange" and (queue is None or s.name == queue)
                ]
            elif queue is None:
                rows = await broker.resources("queues")
            else:
                rows = [
                    await broker.request("GET", f"queues/{segment(broker.vhost)}/{segment(queue)}")
                ]
        rows.sort(key=lambda item: item.get("name", ""))
        return page((fields(row, QUEUE_FIELDS) for row in rows[offset:]), limit, offset)

    def history(self) -> History | None:
        if not self.settings.database:
            return None
        path = Path(self.settings.database).expanduser()
        if not path.is_absolute() or not path.is_file():
            raise AgentError(
                "Set the capture database to an existing absolute path in Preferences."
            )
        return History(path, read_only=True)

    def sessions(self, limit: int, offset: int) -> dict:
        history = self.history()
        sessions = history.sessions(limit=limit + 1, offset=offset) if history else []
        return page(
            (dict(id=s.key, started=s.started, count=s.count) for s in sessions), limit, offset
        )

    def compare_messages(
        self,
        baseline_session: int,
        baseline_id: int,
        selected_session: int,
        selected_id: int,
        ignored: list[str] | None,
        limit: int,
        offset: int,
    ) -> dict:
        history = self.history()
        if history is None:
            raise AgentError("Set a capture database in Preferences first.")
        baseline = saved_message(history, baseline_session, baseline_id)
        selected = saved_message(history, selected_session, selected_id)
        if baseline is None or selected is None:
            raise AgentError("Choose two message_id values from the selected capture sessions.")
        try:
            result = message_diff(
                baseline,
                selected,
                self.rules,
                DEFAULT_IGNORED if ignored is None else tuple(ignored),
            )
        except ValueError as exc:
            raise AgentError(str(exc)) from None
        return page(
            result.changes[offset:], limit, offset, mode=result.mode, truncated=result.truncated
        )

    async def query(
        self,
        session: int,
        sql: str,
        *,
        limit: int = MAX_PAGE,
        offset: int = 0,
        export: Path | None = None,
    ) -> dict:
        history = self.history()
        if history is None:
            raise AgentError("Set a capture database in Preferences first.")
        timeout = min(30, self.settings.query_timeout)
        request = encode(
            {
                "database": str(history.path),
                "session": session,
                "sql": sql,
                "rules": [asdict(rule) for rule in self.rules],
                "timeout": timeout,
                "max_rows": min(MAX_QUERY_ROWS, self.settings.query_rows),
                "memory_mb": self.settings.query_memory,
                "limit": limit,
                "offset": offset,
                "export": str(export) if export else None,
            }
        )
        # This worker gets only the capture and query inputs, with no broker or model environment.
        worker = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-m",
            "burrow.agent.query",
            cwd=Path(sys.executable).parent,
            env={
                key: os.environ[key]
                for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP")
                if key in os.environ
            },
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(timeout + 10):
                output, _ = await worker.communicate(request.encode("ascii"))
        except TimeoutError:
            raise AgentError("The SQL worker exceeded its time limit.") from None
        finally:
            if worker.returncode is None:
                with suppress(ProcessLookupError):
                    worker.kill()
                await worker.wait()
        if worker.returncode or len(output) > MAX_RESPONSE:
            raise AgentError("The isolated SQL worker could not complete the request.")
        result = json.loads(output)
        if "error" in result:
            raise AgentError(result["error"])
        return result

    async def read(
        self, profile: str | None, name: str, count: int, *, snapshot: bool, position: str = "first"
    ) -> dict:
        if not 1 <= count <= MAX_READ:
            raise AgentError(f"Read between 1 and {MAX_READ} messages per call.")
        if position not in {"first", "last", "next"}:
            raise AgentError("Choose the first, last or next stream position.")
        async with self.broker(profile, "snapshot" if snapshot else "read") as broker:
            wanted = {"classic", "quorum"} if snapshot else {"stream"}
            if isinstance(broker, DemoBroker):
                resource = next(
                    (s for s in await broker.topology() if s.kind != "Exchange" and s.name == name),
                    None,
                )
                kind = resource.exchange_type if resource else None
            else:
                data = await broker.request(
                    "GET", f"queues/{segment(broker.vhost)}/{segment(name)}"
                )
                kind = data.get("type")
            if kind not in wanted:
                raise AgentError(
                    "Choose a classic or quorum queue." if snapshot else "Choose a native stream."
                )
            source = Source("Queue" if snapshot else "Stream", name, kind, offset=position)
            async with asyncio.timeout(20):
                if snapshot and isinstance(broker, Broker):
                    deliveries = await broker.snapshot(
                        source, count, max_body_bytes=MAX_CAPTURE_BYTES
                    )
                else:
                    deliveries = []
                    size = 0
                    async with broker.export_messages(source, count, 2, ack_stream=False) as (
                        _,
                        feed,
                    ):
                        async for delivery in feed:
                            size += capture_size(delivery)
                            if size > MAX_CAPTURE_BYTES:
                                raise AgentError(
                                    "The broker sample exceeds the MCP read size limit."
                                )
                            deliveries.append(delivery)
            vhost = broker.vhost
        if sum(map(capture_size, deliveries)) > MAX_CAPTURE_BYTES:
            raise AgentError("The broker sample exceeds the MCP read size limit.")
        # Captures are single calls. Return the prefix that fits, with no repeat cursor.
        result = await asyncio.to_thread(
            page,
            (
                project(QueryMessage(i, source, vhost, d), self.rules)
                for i, d in enumerate(deliveries, 1)
            ),
            count,
        )
        result["truncated"] = result.pop("next_offset") is not None or any(
            "omitted" in row for row in result["items"]
        )
        return result

    def catalog(self) -> list[MessageDraft]:
        return [] if self.demo else Catalog(self.path.with_suffix(".messages.sqlite3")).entries()

    def catalog_page(self, limit: int, offset: int) -> dict:
        return page(
            (
                dict(key=d.key, title=d.title, group=d.group, kind=d.kind)
                | ({"templated": True} if d.templated else {})
                for d in self.catalog()[offset:]
            ),
            limit,
            offset,
        )

    def catalog_entry(self, key: str) -> dict:
        draft = next((entry for entry in self.catalog() if entry.key == key), None)
        if draft is None:
            raise AgentError("No catalog entry has that identifier.")
        body = draft.body.encode("utf-8")
        properties = "{}"
        if draft.kind == "amqp":
            raw = draft.options.get("properties") or "{}"
            if not isinstance(raw, str):
                raise AgentError("The catalog entry has invalid AMQP properties.")
            properties = raw
            if draft.options.get("format") == "base64":
                body = base64.b64decode(b"".join(body.split()), validate=True)
        if draft.masks:
            properties = json.dumps(draft.with_masks(json.loads(properties)))
        delivery = Delivery("", draft.exchange, draft.routing_key, body, properties)
        if capture_size(delivery) > MAX_CAPTURE_BYTES:
            raise AgentError("The catalog entry exceeds the MCP read size limit.")
        return {
            "key": draft.key,
            "kind": draft.kind,
            "message": project(QueryMessage(1, Source("Catalog", ""), None, delivery), self.rules),
        }

    def shared_catalogs(self, limit: int, offset: int) -> dict:
        states = [] if self.demo else SharedCatalogs(self.path).sources()
        return page(
            (
                dict(
                    alias=state.source.alias,
                    kind=state.source.kind,
                    version=state.current,
                    pinned=state.pin,
                    catalog_id=state.index.id if state.index else None,
                )
                for state in states[offset:]
            ),
            limit,
            offset,
        )

    def shared_entries(self, alias: str, search: str, limit: int, offset: int) -> dict:
        if self.demo:
            return page([], limit, offset)
        catalogs = SharedCatalogs(self.path)
        bundle = catalogs.cached(catalogs.state(alias))
        drafts = (
            []
            if bundle is None
            else [
                entry
                for entry in bundle.messages
                if search.casefold() in f"{entry.title} {entry.group} {entry.key}".casefold()
            ]
        )
        return page(
            (
                dict(
                    key=entry.key,
                    title=entry.title,
                    group=entry.group,
                    kind=entry.kind,
                    templated=entry.templated,
                )
                for entry in drafts[offset:]
            ),
            limit,
            offset,
        )

    def shared_entry(self, alias: str, key: str) -> dict:
        if self.demo:
            raise AgentError("Demo mode has no shared catalogs.")
        entry = SharedCatalogs(self.path).get(alias, key)
        return {"key": entry.key, "kind": entry.kind, "message": masked_entry(entry, self.rules)}

    def render_template(self, key: str, values: dict[str, str], sequence: int) -> dict:
        draft = next((entry for entry in self.catalog() if entry.key == key), None)
        if draft is None or not draft.templated:
            raise AgentError("Choose a catalog entry with payload templating enabled.")
        if not 1 <= sequence <= 1_000_000:
            raise AgentError("Choose a sequence from 1 to 1,000,000.")
        mode = str(draft.options.get("format", "json"))
        if draft.kind == "amqp" and mode == "base64":
            raise AgentError("Templates use JSON or text bodies.")
        try:
            body = PayloadTemplate.compile(
                draft.body, json_payload=draft.kind == "delivery" or mode == "json"
            ).render(values, sequence)
            if draft.kind == "amqp":
                payload, props = prepare_body(body, mode, str(draft.options.get("properties", "")))
            else:
                lsj = mode == "hds-lsj"
                for line in body.splitlines() if lsj else (body,):
                    json.loads(line)
                payload = body.encode()
                props = {"content_type": "application/lsj" if lsj else "application/json"}
        except ValueError, RecursionError:
            raise AgentError(
                "The template could not be rendered. Check its variables and payload format."
            ) from None
        delivery = Delivery(
            "", draft.exchange, draft.routing_key, payload, json.dumps(draft.with_masks(props))
        )
        return {
            "key": draft.key,
            "message": project(QueryMessage(1, Source("Catalog", ""), None, delivery), self.rules),
        }

    async def export(self, session: int, sql: str, filename: str) -> dict:
        if not self.settings.agent_export_dir:
            raise AgentError("Configure an agent export directory in Preferences first.")
        root = Path(self.settings.agent_export_dir).expanduser()
        if not root.is_absolute() or not root.is_dir():
            raise AgentError("Choose an existing absolute agent export directory.")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}\.(csv|jsonl|parquet)", filename):
            raise AgentError("Choose a .csv, .jsonl or .parquet filename without directories.")
        destination = root.resolve() / filename
        with tempfile.TemporaryDirectory(prefix=".burrow-agent-", dir=destination.parent) as stage:
            temporary = Path(stage) / filename
            result = await self.query(session, sql, export=temporary)
            try:
                os.link(temporary, destination)
            except FileExistsError:
                raise AgentError("Choose a new export filename.") from None
        return {"filename": filename, "rows": result["rows"]}

    async def publish(
        self, profile: str, exchange: str, routing_key: str, messages: list[str]
    ) -> dict:
        if not 1 <= len(messages) <= PUBLISH_LIMIT:
            raise AgentError(f"Publish between 1 and {PUBLISH_LIMIT} messages per call.")
        bodies = [message.encode("utf-8") for message in messages]
        async with self.broker(profile, "publish") as broker:
            await asyncio.to_thread(
                reserve_publish,
                self.path.with_suffix(".agent-rates.sqlite3"),
                broker.identity,
                len(bodies),
            )
            confirmed = 0
            try:
                async with asyncio.timeout(30), broker.publisher(exchange, routing_key) as send:
                    for body in bodies:
                        await send(body, {"content_type": "text/plain"})
                        confirmed += 1
            except BrokerError, TimeoutError:
                raise AgentError(
                    f"Publish stopped after {confirmed} confirmed messages. Check the broker before retrying."
                ) from None
        return {"confirmed": confirmed}


@dataclass(frozen=True)
class DeadLetterCapture:
    token: str
    expires: float
    profile: str
    scope: str
    management: str
    queue: str
    deliveries: tuple[Delivery, ...]


class AgentDeadLetters:
    """One bounded, short-lived replay sample for the stdio client."""

    def __init__(self) -> None:
        self.capture: DeadLetterCapture | None = None
        self.reviewed: tuple[str, tuple[tuple[int, str, str], ...]] | None = None

    async def queues(
        self, workspace: AgentWorkspace, profile: str | None, limit: int, offset: int
    ) -> dict:
        async with workspace.broker(profile, "snapshot") as broker:
            topology = await load_snapshot(broker)
            marks = workspace.settings.dead_letter_marks.get(dead_letters.scope_for(broker), [])
        found = dead_letters.discover(topology, marks)
        return page(
            (dict(queue=name, detected_from=found[name]) for name in list(found)[offset:]),
            limit,
            offset,
        )

    async def sample(
        self, workspace: AgentWorkspace, profile: str | None, queue: str, count: int
    ) -> dict:
        if not 1 <= count <= dead_letters.MAX_SAMPLE:
            raise AgentError("Choose a sample size from 1 to 100.")
        chosen = profile if profile is not None else workspace.settings.profile
        async with workspace.broker(chosen, "snapshot") as broker:
            if not isinstance(broker, Broker):
                raise AgentError("A writable broker profile is required.")
            deliveries = await dead_letters.sample(broker, queue, count)
            rows = await asyncio.to_thread(
                dead_letters.inspect, deliveries, queue, broker.vhost, workspace.rules
            )
            capture = DeadLetterCapture(
                uuid4().hex,
                monotonic() + 300,
                chosen,
                dead_letters.scope_for(broker),
                workspace.profile(chosen).management,
                queue,
                deliveries,
            )
        self.capture = capture
        self.reviewed = None
        groups = dead_letters.group(death for death, _ in rows)
        result = page(
            (dict(asdict(death), messages=numbers) for death, numbers in groups),
            len(groups),
            sample_id=capture.token,
            sampled=len(rows),
        )
        result["truncated"] = result.pop("next_offset") is not None or any(
            "omitted" in item for item in result["items"]
        )
        return result

    async def copy(
        self,
        workspace: AgentWorkspace,
        profile: str,
        token: str,
        numbers: list[int],
        route: tuple[str, str] | None,
        confirm: bool,
    ) -> dict:
        capture = self.capture
        if capture is not None and capture.expires <= monotonic():
            self.capture = capture = None
        if capture is None or capture.token != token or capture.profile != profile:
            raise AgentError("Use a current dead-letter sample from this profile.")
        if not 1 <= len(numbers) <= PUBLISH_LIMIT or len(set(numbers)) != len(numbers):
            raise AgentError(f"Choose 1 to {PUBLISH_LIMIT} distinct sample message IDs.")
        async with workspace.broker(profile, "replay") as broker:
            if (
                not isinstance(broker, Broker)
                or dead_letters.scope_for(broker) != capture.scope
                or workspace.profile(profile).management != capture.management
            ):
                raise AgentError("The profile connection changed. Take a new sample.")
            rows = await asyncio.to_thread(
                dead_letters.inspect,
                capture.deliveries,
                capture.queue,
                broker.vhost,
                workspace.rules,
            )
            try:
                items = dead_letters.replay_items(
                    capture.deliveries, (death for death, _ in rows), numbers, route
                )
            except ValueError as exc:
                raise AgentError(str(exc)) from None
            reviewed = (token, tuple((item.number, item.exchange, item.key) for item in items))
            if not confirm:
                topology = await load_snapshot(broker)
                # Routing effects can disclose a masked header's value on a headers exchange.
                visible = tuple(
                    item
                    for item in items
                    if not item.exchange
                    or (
                        rows[item.number - 1][1]["headers"] is not None
                        and json.loads(rows[item.number - 1][1]["headers"])
                        == (item.delivery.metadata.get("headers") or {})
                    )
                )
                decisions = await asyncio.to_thread(dead_letters.preview, topology, visible)
                if self.capture is not capture:
                    raise AgentError("The sample changed. Preview the latest sample.")
                self.reviewed = reviewed
                return page(
                    (
                        dict(
                            number=item.number,
                            exchange=item.exchange,
                            routing_key=item.key,
                            destinations=decisions.get(item.number),
                        )
                        for item in items
                    ),
                    len(items),
                    mode="copy",
                    confirmation_required=True,
                )
            if self.capture is not capture or self.reviewed != reviewed:
                raise AgentError("Preview the selected messages and route before confirming.")
            self.reviewed = None
            await asyncio.to_thread(
                reserve_publish,
                workspace.path.with_suffix(".agent-rates.sqlite3"),
                broker.identity,
                len(items),
            )
            outcomes: list[dead_letters.ReplayResult] = []
            try:
                async with asyncio.timeout(35):
                    await dead_letters.replay(broker, capture.queue, items, report=outcomes.append)
            except TimeoutError:
                reported = {outcome.number for outcome in outcomes}
                outcomes.extend(
                    dead_letters.ReplayResult(item.number, "Stopped · copy unconfirmed")
                    for item in items
                    if item.number not in reported
                )
        return {"mode": "copy", "items": [asdict(result) for result in outcomes]}
