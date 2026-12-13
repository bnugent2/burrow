from __future__ import annotations

import fnmatch
import json
import re
import secrets
from functools import lru_cache
from importlib import import_module
from pathlib import Path

FILTER_FIELD = re.compile(r'(?:^|\s)(header|json)\.([\w.-]+)=(?:"([^"]*)"|([^\s]+))(?=\s|$)')
MISSING = object()


def payload_filter(query: str) -> tuple[str, tuple[tuple[str, str, str], ...]]:
    fields = tuple(
        (domain, name, (quoted or value).casefold())
        for domain, name, quoted, value in FILTER_FIELD.findall(query)
    )
    return FILTER_FIELD.sub(" ", query).strip(), fields


def match_payload(delivery, fields: tuple[tuple[str, str, str], ...]) -> bool:
    return match_values(
        fields,
        headers=delivery.metadata.get("headers") or {} if fields else {},
        payload=delivery.json_body if any(domain == "json" for domain, _, _ in fields) else None,
    )


def match_values(
    fields: tuple[tuple[str, str, str], ...], *, headers, payload, properties=None
) -> bool:
    for domain, name, expected in fields:
        if domain == "header":
            value = headers.get(name, MISSING) if isinstance(headers, dict) else MISSING
        elif domain == "property":
            value = properties.get(name, MISSING) if isinstance(properties, dict) else MISSING
        else:
            value = payload
            for piece in name.split("."):
                if isinstance(value, dict):
                    value = value.get(piece, MISSING)
                elif (
                    isinstance(value, list)
                    and piece.isascii()
                    and piece.isdigit()
                    and len(piece) <= 8
                ):
                    index = int(piece)
                    value = value[index] if index < len(value) else MISSING
                else:
                    value = MISSING
                    break
        if value is MISSING:
            return False
        actual = (
            value
            if isinstance(value, str)
            else json.dumps(value, ensure_ascii=False, sort_keys=True)
        )
        if actual.casefold() != expected:
            return False
    return True


@lru_cache(maxsize=8)
def protobuf_classes(config: Path, modified: int):
    try:
        descriptor_pb2 = import_module("google.protobuf.descriptor_pb2")
        message_factory = import_module("google.protobuf.message_factory")
    except ImportError:
        raise ValueError("Install the proto extra for Protobuf decoding.") from None
    settings = json.loads(config.read_text(encoding="utf-8"))
    if not isinstance(settings, dict) or not isinstance(settings.get("routes"), dict):
        raise ValueError("Decoder config needs a descriptor file and a routes object.")
    descriptor = config.parent / settings["descriptor"]
    with descriptor.open("rb") as file:
        data = file.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024:
        raise ValueError("The Protobuf descriptor exceeds 4 MiB.")
    descriptor_type = descriptor_pb2.DESCRIPTOR.message_types_by_name["FileDescriptorSet"]
    definitions = message_factory.GetMessageClass(descriptor_type).FromString(data)
    return message_factory.GetMessages(definitions.file), settings["routes"]


def decode_proto(config: str, route: str, data: bytes) -> str | None:
    if not config:
        return None
    path = Path(config).expanduser()
    try:
        json_format = import_module("google.protobuf.json_format")
        proto_message = import_module("google.protobuf.message")
    except ImportError:
        raise ValueError("Install the proto extra for Protobuf decoding.") from None
    try:
        classes, routes = protobuf_classes(path, path.stat().st_mtime_ns)
        name = routes.get(route) or next(
            (name for pattern, name in routes.items() if fnmatch.fnmatchcase(route, pattern)), None
        )
        if name is None:
            return None
        message = classes[name]()
        message.ParseFromString(data)
        return json_format.MessageToJson(message, preserving_proto_field_name=True)
    except (KeyError, TypeError, OSError, proto_message.DecodeError) as exc:
        raise ValueError(
            "Cannot decode this payload. Check the local descriptor and routing rules."
        ) from exc


def bookmark_id(delivery) -> bytes:
    # An in-memory fingerprint distinguishes different deliveries, including equal payloads.
    from hashlib import blake2b

    key = blake2b(digest_size=16, key=BOOKMARK_KEY)
    for value in (delivery.received, delivery.exchange, delivery.routing_key, delivery.properties):
        key.update(value.encode())
        key.update(b"\x00")
    key.update(delivery.body)
    return key.digest()


BOOKMARK_KEY = secrets.token_bytes(16)
