from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from burrow.broker.client import Broker, BrokerError, DemoBroker
from burrow.core.config import write_private
from burrow.core.models import Delivery, Source, capture_time, terminal_text
from burrow.publish.delivery_stream import topology_dataset

QUEUE_WARNING = (
    "Queue exports hold deliveries unacknowledged and then requeue them. Other consumers may see "
    "redelivery or changed ordering. Quorum queues may dead-letter deliveries at their delivery limit."
)


def parse_file_size(value: str) -> int:
    value = value.strip().casefold()
    if not value:
        return 0
    match = re.fullmatch(r"([0-9]{1,18})\s*(b|kb|mb|gb|kib|mib|gib)?", value)
    if match is None:
        raise ValueError("Enter a size such as 64 MiB, a byte count, or 0 to disable rotation.")
    amount, unit = match.groups()
    multiplier = {
        "kb": 1000,
        "mb": 1000**2,
        "gb": 1000**3,
        "kib": 1024,
        "mib": 1024**2,
        "gib": 1024**3,
    }
    return int(amount) * multiplier.get(unit or "b", 1)


def parse_offset(value: str) -> str | int | datetime:
    value = value.strip()
    if value in {"first", "last", "next"} or re.fullmatch(r"[0-9]+[YMDhms]", value):
        return value
    if value.isascii() and value.isdecimal() and int(value) < 2**63:
        return int(value)
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError
        return stamp.astimezone(UTC)
    except ValueError:
        raise ValueError(
            "Use first, last, next, a non-negative offset, an interval such as 5m, or an ISO timestamp with timezone."
        ) from None


@dataclass(frozen=True)
class Target:
    name: str
    kind: str
    limit: int = 1000
    idle: float = 5
    offset: str = "first"

    def source(self) -> Source:
        if not isinstance(self.name, str) or not self.name or self.kind not in ("Queue", "Stream"):
            raise ValueError("Choose a queue or stream.")
        if (
            type(self.limit) is not int
            or not 1 <= self.limit <= 65535
            or type(self.idle) not in (int, float)
            or not math.isfinite(self.idle)
            or not 0.1 <= self.idle <= 60
            or not isinstance(self.offset, str)
        ):
            raise ValueError(
                "Use 1–65,535 messages and an idle timeout between 0.1 and 60 seconds."
            )
        return Source(
            self.kind,
            self.name,
            offset=parse_offset(self.offset) if self.kind == "Stream" else "next",
        )


@dataclass(frozen=True)
class Plan:
    targets: tuple[Target, ...]
    output: str = "./dump"
    workers: int = 3
    compression: str = "plain"
    split: bool = False
    strict: bool = False
    max_file_bytes: int = 0

    def validate(self) -> None:
        if not self.targets or not isinstance(self.output, str) or not self.output.strip():
            raise ValueError("Select one or more targets and an output directory.")
        if (
            type(self.workers) is not int
            or not 1 <= self.workers <= 8
            or self.compression not in ("plain", "gzip", "zip")
        ):
            raise ValueError("Choose 1–8 workers and a supported format.")
        if type(self.split) is not bool or type(self.strict) is not bool:
            raise ValueError("Export switches must be true or false.")
        if type(self.max_file_bytes) is not int or self.max_file_bytes < 0:
            raise ValueError("Use a non-negative maximum file size in bytes.")
        for target in self.targets:
            target.source()
        if len({(target.kind, target.name) for target in self.targets}) != len(self.targets):
            raise ValueError("An export plan may list a target only once.")

    @classmethod
    def load(cls, path: Path) -> Plan:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            plan = cls(targets=tuple(Target(**item) for item in raw.pop("targets")), **raw)
            plan.validate()
            return plan
        except AttributeError, TypeError, KeyError, ValueError:
            raise ValueError("Invalid Burrow export plan.") from None

    def save(self, path: Path, *, exclusive: bool = False) -> None:
        self.validate()
        write_private(path, asdict(self), exclusive=exclusive)


@dataclass(frozen=True)
class Result:
    target: Target
    count: int = 0
    expected: int | None = None
    state: str = "Waiting"
    reason: str = ""
    oversized_parts: int = 0


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", name).strip(".")[:75] or "empty"
    return f"{cleaned}-{hashlib.sha256(name.encode()).hexdigest()[:8]}"


def record(delivery: Delivery, index: int, strict: bool) -> dict:
    decoded = delivery.decoded
    if strict and decoded.error:
        raise ValueError(decoded.error)
    form, body = decoded.export()
    return {
        "index": index,
        "received": delivery.received,
        "exchange": delivery.exchange,
        "routing_key": delivery.routing_key,
        "properties": json.loads(delivery.properties),
        "encodings": decoded.encodings,
        "body_format": form,
        "body": body,
        **({"decode_error": decoded.error} if decoded.error else {}),
    }


@dataclass
class ExportPart:
    path: Path
    number: int
    size: int
    count: int = 0

    def footer(self, count: int, complete: bool, oversized: bool) -> bytes:
        # Equal-width booleans keep the byte calculation independent of final run status.
        state = "true " if complete else "false"
        large = "true " if oversized else "false"
        return (
            f'\n],"summary":{{"message_count":{count},"complete":{state},"oversized":{large}}}}}\n'
        ).encode("ascii")


class TargetFiles:
    def __init__(self, directory: Path, index: int, plan: Plan, target: Target, vhost: str) -> None:
        self.directory = directory
        self.prefix = f"{index + 1:03d}-{safe_name(target.name)}"
        self.meta: dict[str, str | None | int] = {
            "name": target.name,
            "kind": target.kind,
            "vhost": vhost,
            "started": capture_time(),
            "offset": target.offset if target.kind == "Stream" else None,
        }
        self.split = plan.split
        self.compression = plan.compression
        self.limit = plan.max_file_bytes
        self.current: dict[str | None, ExportPart] = {}
        self.parts: list[ExportPart] = []

    def write(self, value: dict) -> None:
        key = value["routing_key"] if self.split else None
        data = json.dumps(value, ensure_ascii=True, allow_nan=False).encode("ascii")
        part = self.current.get(key) or self.file(key, 1)
        if (
            self.limit
            and part.count
            and (
                part.size + 2 + len(data) + len(part.footer(part.count + 1, False, False))
                > self.limit
            )
        ):
            part = self.file(key, part.number + 1)
        chunk = (b",\n" if part.count else b"") + data
        with part.path.open("ab") as handle:
            handle.write(chunk)
        part.count += 1
        part.size += len(chunk)

    def file(self, key: str | None, number: int) -> ExportPart:
        suffix = "" if key is None else "." + safe_name(key)
        rotation = f".part-{number:04d}" if self.limit else ""
        path = self.directory / f"{self.prefix}{suffix}{rotation}.json.partial"
        meta = dict(self.meta)
        if key is not None:
            meta["routing_key"] = key
        if self.limit:
            meta["part"] = number
        header = ('{"meta":' + json.dumps(meta, ensure_ascii=True) + ',"messages":[\n').encode(
            "ascii"
        )
        with path.open("xb") as handle:
            handle.write(header)
        part = ExportPart(path, number, len(header))
        self.current[key] = part
        self.parts.append(part)
        return part

    def finish(self, result: Result) -> int:
        if not self.parts:
            self.file(None, 1)
        oversized_parts = 0
        for part in self.parts:
            path = part.path
            complete = result.state == "Complete"
            if self.limit:
                oversized = part.size + len(part.footer(part.count, complete, False)) > self.limit
                oversized_parts += oversized
                footer = part.footer(part.count, complete, oversized)
            else:
                summary = {
                    "message_count": part.count,
                    "expected": result.expected,
                    "complete": complete,
                    "stop_reason": result.reason,
                }
                footer = ('\n],"summary":' + json.dumps(summary, ensure_ascii=True) + "}\n").encode(
                    "ascii"
                )
            with path.open("ab") as handle:
                handle.write(footer)
            target = path.with_suffix("")
            if self.compression == "gzip":
                target = target.with_suffix(".json.gz")
                temporary = target.with_suffix(".gz.partial")
                with path.open("rb") as source, gzip.open(temporary, "wb") as output:
                    shutil.copyfileobj(source, output)
                os.replace(temporary, target)
                path.unlink()
            else:
                os.replace(path, target)
        return oversized_parts


def archive(directory: Path) -> Path:
    partial = directory / "capture.zip.partial"
    target = directory / "capture.zip"
    files = list(directory.glob("*.json"))
    with ZipFile(partial, "w", ZIP_DEFLATED) as bundle:
        for path in files:
            bundle.write(path, path.name)
    os.replace(partial, target)
    for path in files:
        path.unlink()
    return target


@dataclass
class ExportControl:
    resume: asyncio.Event
    cancel: asyncio.Event

    @classmethod
    def create(cls) -> ExportControl:
        resume = asyncio.Event()
        resume.set()
        return cls(resume, asyncio.Event())

    def stop(self) -> None:
        self.cancel.set()
        self.resume.set()


async def wait_delivery(iterator, cancel: asyncio.Task):
    next_message = asyncio.create_task(anext(iterator))
    try:
        done, _ = await asyncio.wait((next_message, cancel), return_when=asyncio.FIRST_COMPLETED)
        if cancel in done:
            raise asyncio.CancelledError
        return next_message.result()
    finally:
        if not next_message.done():
            next_message.cancel()
        await asyncio.gather(next_message, return_exceptions=True)


async def export_target(
    broker: Broker | DemoBroker,
    plan: Plan,
    target: Target,
    index: int,
    directory: Path,
    control: ExportControl,
    report: Callable[[Result], None],
) -> Result:
    result = Result(target, state="Reading")
    report(result)
    files = TargetFiles(directory, index, plan, target, getattr(broker, "vhost", "/"))
    cancelled = asyncio.create_task(control.cancel.wait())
    try:
        async with broker.export_messages(target.source(), target.limit, target.idle) as (
            expected,
            deliveries,
        ):
            result = replace(result, expected=expected)
            while result.count < target.limit:
                try:
                    delivery = await wait_delivery(deliveries, cancelled)
                except StopAsyncIteration:
                    break
                value = await asyncio.to_thread(record, delivery, result.count + 1, plan.strict)
                writer = asyncio.create_task(asyncio.to_thread(files.write, value))
                try:
                    await asyncio.shield(writer)
                except asyncio.CancelledError:
                    await writer
                    result = replace(result, count=result.count + 1)
                    raise
                result = replace(result, count=result.count + 1)
                report(result)
        if result.expected is not None and result.count < result.expected:
            result = replace(result, state="Partial", reason="Queue depth changed while reading.")
        else:
            reason = (
                "Message limit reached."
                if result.count == target.limit
                else "Idle timeout reached."
                if result.expected is None
                else "Ready messages read."
            )
            result = replace(result, state="Complete", reason=reason)
    except asyncio.CancelledError:
        result = replace(result, state="Cancelled", reason="Cancelled")
    except Exception as exc:
        reason = (
            terminal_text(str(exc))
            if isinstance(exc, (ValueError, BrokerError))
            else type(exc).__name__
        )
        result = replace(result, state="Partial", reason=reason)
    finally:
        cancelled.cancel()
        await asyncio.gather(cancelled, return_exceptions=True)
    try:
        oversized_parts = await asyncio.to_thread(files.finish, result)
        result = replace(result, oversized_parts=oversized_parts)
    except OSError:
        result = replace(result, state="Partial", reason="Could not finalize the output files.")
    report(result)
    return result


async def run_exports(
    broker: Broker | DemoBroker,
    plan: Plan,
    control: ExportControl,
    report: Callable[[Result], None] = lambda result: None,
) -> tuple[Path, list[Result]]:
    plan.validate()
    if broker.read_only and any(target.kind == "Queue" for target in plan.targets):
        raise ValueError(
            "Queue exports are unavailable on a read-only profile. Use a native stream."
        )
    if broker.delivery_stream and any(
        target.kind == "Queue" and topology_dataset(target.name) is not None
        for target in plan.targets
    ):
        raise ValueError("Use a native stream or export captured batches for Delivery Stream data.")
    available = {(source.kind, source.name) for source in await broker.topology()}
    if any((target.kind, target.name) not in available for target in plan.targets):
        raise ValueError(
            "One or more targets are missing or their broker type changed. Refresh the target list."
        )
    base = Path(plan.output).expanduser()
    base.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="burrow-", dir=base))
    results = [Result(target) for target in plan.targets]
    waiting = iter(enumerate(plan.targets))
    failed = False

    async def worker() -> None:
        nonlocal failed
        while not failed and not control.cancel.is_set():
            await control.resume.wait()
            if control.cancel.is_set() or failed:
                break
            item = next(waiting, None)
            if item is None:
                return
            index, target = item
            result = await export_target(broker, plan, target, index, directory, control, report)
            results[index] = result
            if result.state == "Partial":
                failed = True
                control.resume.set()

    await asyncio.gather(*(worker() for _ in range(min(plan.workers, len(plan.targets)))))
    for index, result in enumerate(results):
        if result.state == "Waiting":
            result = replace(result, state="Skipped", reason="Dispatch stopped.")
            results[index] = result
            report(result)
    if plan.compression == "zip":
        try:
            await asyncio.to_thread(archive, directory)
        except OSError:
            raise BrokerError(
                f"ZIP could not be completed. Captures are in {terminal_text(str(directory))}."
            ) from None
    return directory, results
