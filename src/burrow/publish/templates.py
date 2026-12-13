"""Bounded substitution for catalog payloads."""

from __future__ import annotations

import gzip
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from secrets import randbelow
from uuid import uuid4

from burrow.publish.delivery import MAX_BODY, DeliveryPublish

TOKEN = re.compile(r"{{\s*([a-z]+(?::[A-Za-z_][A-Za-z_0-9-]{0,39})?)\s*}}")
BUILTINS = {"uuid", "timestamp", "sequence", "random"}


@dataclass(frozen=True)
class Variable:
    name: str
    quoted: bool


@dataclass(frozen=True)
class PayloadTemplate:
    parts: tuple[str | Variable, ...]
    prompts: tuple[str, ...]
    json_payload: bool

    @classmethod
    def compile(cls, text: str, *, json_payload: bool) -> PayloadTemplate:
        if len(text.encode()) > MAX_BODY:
            raise ValueError("Template bodies are limited to 8 MiB.")
        parts: list[str | Variable] = []
        prompts: dict[str, None] = {}
        quoted = escaped = False
        start = 0
        while (end := text.find("{{", start)) != -1:
            literal = text[start:end]
            parts.append(literal)
            if json_payload:
                for char in literal:
                    if escaped:
                        escaped = False
                    elif quoted and char == "\\":
                        escaped = True
                    elif char == '"':
                        quoted = not quoted
                if escaped:
                    raise ValueError("Place template variables outside JSON escape sequences.")
            token = TOKEN.match(text, end)
            if token is None:
                raise ValueError("Invalid template variable. Use a name such as {{uuid}}.")
            name = token[1]
            if name.startswith("prompt:"):
                prompts[name[7:]] = None
            elif name not in BUILTINS:
                raise ValueError(f"Unknown template variable: {name}.")
            parts.append(Variable(name, quoted))
            start = token.end()
        if len(prompts) > 12:
            raise ValueError("Use at most 12 prompted fields per template.")
        parts.append(text[start:])
        return cls(tuple(parts), tuple(prompts), json_payload)

    def render(self, prompts: dict[str, str], sequence: int = 1) -> str:
        if sequence < 1:
            raise ValueError("Start the sequence at 1 or higher.")
        for field in self.prompts:
            value = prompts.get(field)
            if not value or len(value.encode()) > 4096:
                raise ValueError(f"Enter a value of up to 4 KiB for {field}.")

        values: dict[str, str | int] = {
            "uuid": str(uuid4()),
            "timestamp": datetime.now(UTC).isoformat(),
            "sequence": sequence,
            "random": randbelow(1_000_000_000),
            **{f"prompt:{field}": prompts[field] for field in self.prompts},
        }
        chunks = []
        size = 0
        for part in self.parts:
            if isinstance(part, str):
                chunk = part
            else:
                value = values[part.name]
                if part.quoted:
                    chunk = json.dumps(str(value), ensure_ascii=False)[1:-1]
                elif self.json_payload:
                    chunk = json.dumps(value, ensure_ascii=False)
                else:
                    chunk = str(value)
            size += len(chunk.encode())
            if size > MAX_BODY:
                raise ValueError("The rendered body exceeds 8 MiB.")
            chunks.append(chunk)
        return "".join(chunks)

    def delivery_batches(
        self, spec: DeliveryPublish, batch_size: int
    ) -> list[tuple[PayloadTemplate, dict]]:
        # Let the normal Delivery Stream parser split the records once. Use JSON
        # strings to carry placeholder positions through parsing and serialization.
        marker = "__burrow_" + uuid4().hex + "_"
        chunks = []
        for part in self.parts:
            if isinstance(part, str):
                chunks.append(part)
            else:
                key = part.name.replace(":", ".")
                chunks.append(f"{marker}q{key}__" if part.quoted else f'"{marker}b{key}__"')
        pattern = re.compile(rf'"{marker}b([\w.-]+?)__"|{marker}q([\w.-]+?)__')
        result = []
        for body, props in spec.batches("".join(chunks), batch_size):
            if spec.compress:
                body = gzip.decompress(body)
            raw = body.decode()
            if re.search(rf'{marker}q[\w.-]+?__[^"\\]*(?:\\.[^"\\]*)*"\s*:', raw):
                raise ValueError("Use Delivery Stream template variables in values.")
            parts: list[str | Variable] = []
            prompts: dict[str, None] = {}
            start = 0
            for match in pattern.finditer(raw):
                parts.append(raw[start : match.start()])
                name = (match[1] or match[2]).replace(".", ":")
                parts.append(Variable(name, match[2] is not None))
                if name.startswith("prompt:"):
                    prompts[name[7:]] = None
                start = match.end()
            parts.append(raw[start:])
            result.append((PayloadTemplate(tuple(parts), tuple(prompts), True), props))
        return result
