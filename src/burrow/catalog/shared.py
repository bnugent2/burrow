"""Versioned shared catalogs. The index contains hashes, never paths or credentials."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from importlib.metadata import version as installed_version
from typing import Any

from packaging.version import Version

from burrow.catalog.store import MAX_COLLECTION_BYTES, MessageDraft
from burrow.core.amqp_payload import prepare_body
from burrow.core.masking import declared_masks
from burrow.publish.delivery import DeliveryPublish, RunSize
from burrow.publish.templates import PayloadTemplate

INDEX = "catalog-index.json"
MAX_INDEX = 512 * 1024
MAX_ENTRIES = 1000
FORMAT = 2
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
SEMVER = re.compile(
    r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z"
)
SENSITIVE = re.compile(
    r"(authorization|password|passwd|secret|token|apikey|accesskey|privatekey|email|creditcard|cardnumber)",
    re.IGNORECASE,
)
CREDENTIAL_FIELD = re.compile(
    r'"(?:password|passwd|secret|access[_-]?token|api[_-]?key)"\s*:\s*"(?!(?:{{)|")',
    re.IGNORECASE,
)
SECRET = re.compile(
    r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"
    r"|\b(?:gh[pousr]_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9_-]{16,})\b"
)


class CatalogError(ValueError):
    pass


def release_order(value: str) -> tuple:
    match = SEMVER.fullmatch(value) if isinstance(value, str) and len(value) <= 80 else None
    if match is None:
        raise CatalogError("Use a semantic version such as 1.2.3 or 1.2.3-rc.1.")
    prerelease = match[4].split(".") if match[4] else []
    if any(part.isdigit() and len(part) > 1 and part[0] == "0" for part in prerelease):
        raise CatalogError("Semantic version numbers cannot have leading zeros.")
    return (
        int(match[1]),
        int(match[2]),
        int(match[3]),
        not prerelease,
        tuple((0, int(part)) if part.isdigit() else (1, part) for part in prerelease),
    )


def bump(base: str | None, level: str) -> str:
    if level not in ("major", "minor", "patch"):
        raise CatalogError("Choose a major, minor, or patch release.")
    if base is None:
        return "1.0.0" if level == "major" else "0.1.0" if level == "minor" else "0.0.1"
    major, minor, patch = release_order(base)[:3]
    match level:
        case "major":
            return f"{major + 1}.0.0"
        case "minor":
            return f"{major}.{minor + 1}.0"
        case _:
            return f"{major}.{minor}.{patch + 1}"


def bundle_path(version: str) -> str:
    release_order(version)
    return f"versions/{version}.json"


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def canonical(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()


def _object(fields: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in fields:
        if key in result:
            raise CatalogError("Catalog JSON contains a duplicate field.")
        result[key] = value
    return result


def load_json(raw: bytes, limit: int) -> dict:
    if len(raw) > limit:
        raise CatalogError("The shared catalog exceeds the size limit.")
    try:
        data = json.loads(raw, object_pairs_hook=_object, parse_constant=_invalid_constant)
    except json.JSONDecodeError, UnicodeError, RecursionError:
        raise CatalogError("The shared catalog contains invalid JSON.") from None
    if not isinstance(data, dict):
        raise CatalogError("Expected a catalog JSON object.")
    return data


def _invalid_constant(_value: str) -> None:
    raise CatalogError("Catalog JSON must use finite numbers.")


def _slug(value: str) -> None:
    if not isinstance(value, str) or SLUG.fullmatch(value) is None:
        raise CatalogError("Use an ID of up to 64 lowercase letters, digits, or hyphens.")


@dataclass(frozen=True)
class CatalogIndex:
    id: str
    versions: dict[str, str]

    @property
    def latest(self) -> str | None:
        return max(self.versions, key=release_order, default=None)

    @classmethod
    def decode(cls, raw: bytes) -> CatalogIndex:
        data = load_json(raw, MAX_INDEX)
        if data.keys() != {"id", "versions"} or not isinstance(data["versions"], dict):
            raise CatalogError("The catalog index has invalid fields.")
        _slug(data["id"])
        versions = data["versions"]
        orders = set()
        for value, checksum in versions.items():
            order = release_order(value)
            if order in orders or not isinstance(checksum, str) or not DIGEST.fullmatch(checksum):
                raise CatalogError(
                    "The index has duplicate version precedence or an invalid SHA-256."
                )
            orders.add(order)
        return cls(data["id"], versions)

    def encode(self) -> bytes:
        raw = canonical(asdict(self))
        self.decode(raw)
        return raw


def _check_draft(draft: MessageDraft) -> None:
    draft.validate()
    if (
        len(draft.exchange.encode()) > 255
        or len(draft.routing_key.encode()) > 255
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", draft.key)
    ):
        raise CatalogError("Shared entries require a stable ID and routes of at most 255 bytes.")
    mode = str(draft.options.get("format", "json" if draft.kind == "amqp" else "data-log"))
    body = draft.body
    placeholders: PayloadTemplate | None = None
    if draft.templated:
        if mode == "base64":
            raise CatalogError("Templates use JSON or text bodies.")
        placeholders = PayloadTemplate.compile(
            body, json_payload=mode == "json" or draft.kind == "delivery"
        )
        body = placeholders.render({name: "preview" for name in placeholders.prompts})
    if draft.kind == "amqp":
        _, properties = prepare_body(body, mode, str(draft.options.get("properties", "")))
        declared_masks(draft.with_masks(properties).get("headers") or {})
    else:
        options = draft.options
        RunSize(
            int(str(options.get("count", "1") or "0")),
            float(str(options.get("rate", "1"))),
            float(str(options.get("seconds") or "0")),
        ).validate()
        spec = DeliveryPublish(
            draft.exchange,
            draft.routing_key,
            str(options.get("app", "burrow.test")),
            str(options.get("source", "catalog")),
            str(options.get("env", "dev")),
            mode,
            str(options.get("event", "create")),
            low_latency=bool(options.get("latency", False)),
            legacy_header=bool(options.get("legacy", False)),
            correlation=str(options.get("correlation", "")),
        )
        spec.batches(body, int(str(options.get("batch") or 0)))
        if placeholders is not None:
            placeholders.delivery_batches(spec, int(str(options.get("batch") or 0)))


@dataclass(frozen=True)
class Bundle:
    id: str
    name: str
    version: str
    min_burrow: str
    release_notes: str
    messages: tuple[MessageDraft, ...]
    format_version: int = FORMAT

    @classmethod
    def decode(cls, raw: bytes, *, compatible: bool = True) -> Bundle:
        data = load_json(raw, MAX_COLLECTION_BYTES)
        fields = {
            "id",
            "name",
            "version",
            "min_burrow",
            "release_notes",
            "messages",
            "format_version",
        }
        if (
            data.keys() != fields
            or type(data["format_version"]) is not int
            or data["format_version"] not in (1, 2)
        ):
            raise CatalogError("Unsupported shared catalog manifest or format version.")
        _slug(data["id"])
        release_order(data["version"])
        min_version = release_order(data["min_burrow"])
        if min_version[3] is False or "+" in data["min_burrow"]:
            raise CatalogError("Use a stable minimum Burrow version.")
        if compatible and Version(installed_version("burrow")) < Version(data["min_burrow"]):
            raise CatalogError(f"This release requires Burrow {data['min_burrow']} or later.")
        if (
            not isinstance(data["name"], str)
            or not 1 <= len(data["name"].strip()) <= 120
            or not isinstance(data["release_notes"], str)
            or len(data["release_notes"]) > 4000
            or not isinstance(data["messages"], list)
            or len(data["messages"]) > MAX_ENTRIES
        ):
            raise CatalogError("The manifest has invalid text or too many entries.")
        messages = []
        keys = set()
        for position, item in enumerate(data["messages"], 1):
            try:
                if (
                    not isinstance(item, dict)
                    or "key" not in item
                    or {"shared_catalog", "shared_key"} & item.keys()
                ):
                    raise CatalogError("Shared entries require a stable ID.")
                if data["format_version"] == 1:
                    item.pop("templated", None)
                    item.pop("masks", None)
                draft = MessageDraft(**item)
                _check_draft(draft)
                if draft.key in keys:
                    raise CatalogError("Duplicate shared entry ID.")
            except TypeError, ValueError, RecursionError:
                raise CatalogError(
                    f"Entry {position} has invalid fields, payload, masks, or a duplicate ID."
                ) from None
            messages.append(draft)
            keys.add(draft.key)
        return cls(
            data["id"],
            data["name"],
            data["version"],
            data["min_burrow"],
            data["release_notes"],
            tuple(messages),
            data["format_version"],
        )

    def encode(self) -> bytes:
        data = asdict(self)
        for entry in data["messages"]:
            entry.pop("shared_catalog")
            entry.pop("shared_key")
        raw = canonical(data)
        self.decode(raw, compatible=False)
        return raw


def checked_bundle(
    index: CatalogIndex, version: str, raw: bytes, *, compatible: bool = True
) -> Bundle:
    if index.versions.get(version) != digest(raw):
        raise CatalogError("Catalog integrity check failed. The release hash does not match.")
    bundle = Bundle.decode(raw, compatible=compatible)
    if bundle.id != index.id or bundle.version != version:
        raise CatalogError("The catalog manifest does not match its index.")
    return bundle


def changes(previous: Bundle | None, next_bundle: Bundle) -> list[dict[str, str]]:
    before = {item.key: item for item in previous.messages} if previous is not None else {}
    after = {item.key: item for item in next_bundle.messages}
    result = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        entry = new or old
        if old != new and entry is not None:
            kind = "added" if old is None else "removed" if new is None else "changed"
            result.append({"change": kind, "key": key, "title": entry.title})
    return result


def _sensitive_field(key: str) -> bool:
    return bool(SENSITIVE.search(re.sub(r"[^\w]|_", "", key)))


def _sensitive_values(value: Any, masks: set[str], path: str = "") -> bool:
    if path in masks:
        return False
    if isinstance(value, dict):
        return any(
            (_sensitive_field(key) and bool(entry) and child not in masks)
            or _sensitive_values(entry, masks, child)
            for key, entry in value.items()
            for child in (f"{path}/{key.replace('~', '~0').replace('/', '~1')}",)
        )
    if isinstance(value, list):
        return any(_sensitive_values(entry, masks, f"{path}/{i}") for i, entry in enumerate(value))
    return False


def warnings(bundle: Bundle) -> list[str]:
    result = []
    for position, draft in enumerate(bundle.messages, 1):
        props = json.loads(str(draft.options.get("properties") or "{}"))
        headers = props.get("headers") or {}
        if any(_sensitive_field(key) and bool(value) for key, value in headers.items()):
            result.append(f"Entry {position}: check the credential-like AMQP headers.")
        if SECRET.search(canonical(asdict(draft)).decode()) or CREDENTIAL_FIELD.search(draft.body):
            result.append(f"Entry {position}: a value resembles a key or token.")
        masks = set(draft.masks) | {rule.path for rule in declared_masks(headers)}
        body = draft.body
        mode = draft.options.get("format", "json")
        if draft.templated:
            template = PayloadTemplate.compile(
                body, json_payload=draft.kind == "delivery" or mode == "json"
            )
            body = template.render({key: key for key in template.prompts})
        if draft.kind == "amqp" and mode == "base64":
            body = prepare_body(body, "base64", "{}")[0].decode(errors="replace")
            if SECRET.search(body):
                result.append(f"Entry {position}: decoded payload resembles a key or token.")
        try:
            documents = body.splitlines() if mode == "hds-lsj" else [body]
            if any(
                _sensitive_values(json.loads(line), masks) for line in documents if line.strip()
            ):
                result.append(f"Entry {position}: add masks or remove sensitive payload fields.")
        except ValueError, RecursionError:
            pass
    return result


def new_release(
    index: CatalogIndex,
    name: str,
    level: str,
    notes: str,
    minimum: str,
    entries: list[MessageDraft],
) -> Bundle:
    if not entries:
        raise CatalogError("Select at least one local catalog entry to publish.")
    return Bundle(
        index.id,
        name.strip(),
        bump(index.latest, level),
        minimum,
        notes.strip(),
        tuple(
            sorted(
                (
                    replace(
                        entry,
                        key=entry.shared_key
                        if entry.shared_catalog == index.id and entry.shared_key
                        else entry.key,
                        shared_catalog="",
                        shared_key="",
                    )
                    for entry in entries
                ),
                key=lambda item: item.key,
            )
        ),
    )


def updated_index(index: CatalogIndex, bundle: Bundle, raw: bytes) -> CatalogIndex:
    if bundle.id != index.id or bundle.version in index.versions:
        raise CatalogError("The release already exists or belongs to another catalog.")
    if index.latest is not None and release_order(bundle.version) <= release_order(index.latest):
        raise CatalogError("Publish a version newer than the current release.")
    return replace(index, versions=index.versions | {bundle.version: digest(raw)})
