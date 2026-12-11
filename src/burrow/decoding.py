from __future__ import annotations

import base64
import bz2
import gzip
import io
import json
import lzma
import re
import zlib
from dataclasses import dataclass
from typing import Any

MAX_OUTPUT = 8 * 1024 * 1024
HEADERS = ("content-encoding", "x-content-encoding", "x-encoding", "encoding", "content_encoding")
NO_OP = {
    "identity",
    "plain",
    "none",
    "utf8",
    "utf-8",
    "ascii",
    "us-ascii",
    "7bit",
    "8bit",
    "binary",
}


@dataclass(frozen=True)
class Decoded:
    data: bytes
    encodings: tuple[str, ...]
    error: str = ""

    def export(self) -> tuple[str, Any]:
        if not self.data:
            return "empty", None
        if not self.error:
            try:
                text = self.data.decode("utf-8")
            except UnicodeError:
                pass
            else:
                try:
                    value = json.loads(text, parse_constant=reject_constant)
                    return "json", value
                except (ValueError, RecursionError):
                    return "text", text
        return "base64", base64.b64encode(self.data).decode("ascii")


def reject_constant(value: str) -> None:
    raise ValueError(value)


def encoding_text(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ",".join(encoding_text(item) for item in value)
    if isinstance(value, bytes):
        return value.decode("ascii", "replace")
    return str(value or "")


def decoding_chain(properties: dict) -> tuple[str, ...]:
    headers = {str(key).lower(): val for key, val in (properties.get("headers") or {}).items()}
    candidates = [properties.get("content_encoding"), *(headers.get(key) for key in HEADERS)]
    for candidate in candidates:
        tokens = tuple(
            value
            for value in re.split(r"[,+|;\s]+", encoding_text(candidate).lower())
            if value and value not in NO_OP
        )
        if tokens:
            return tokens
    return ()


def decode_one(data: bytes, encoding: str) -> bytes:
    if encoding in {"base64", "b64", "base64url"}:
        data = b"".join(data.split())
        return base64.b64decode(data + b"=" * (-len(data) % 4), altchars=b"-_", validate=True)
    if encoding in {"hex", "base16"}:
        return bytes.fromhex(data.decode("ascii"))
    if encoding in {"deflate", "zlib"}:
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            decoder = zlib.decompressobj(wbits)
            try:
                result = decoder.decompress(data, MAX_OUTPUT + 1)
            except zlib.error:
                continue
            if not decoder.eof and len(result) <= MAX_OUTPUT:
                raise ValueError("Incomplete deflate data")
            return result
        raise ValueError("Invalid deflate data")
    if encoding in {"gzip", "x-gzip"}:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as reader:
            return reader.read(MAX_OUTPUT + 1)
    if encoding in {"bz2", "bzip2"}:
        with bz2.BZ2File(io.BytesIO(data)) as reader:
            return reader.read(MAX_OUTPUT + 1)
    if encoding in {"xz", "lzma"}:
        output = bytearray()
        while data:
            decoder = lzma.LZMADecompressor(memlimit=64 * 1024 * 1024)
            output.extend(decoder.decompress(data, max_length=MAX_OUTPUT + 1 - len(output)))
            if len(output) > MAX_OUTPUT:
                break
            if not decoder.eof:
                raise ValueError("Incomplete LZMA data")
            data = decoder.unused_data
        return bytes(output)
    if encoding in {"zstd", "zst"}:
        try:
            import zstandard
        except ImportError:
            raise ValueError("Install the zstd extra to decode zstd messages") from None
        try:
            with zstandard.ZstdDecompressor(max_window_size=MAX_OUTPUT // 1024).stream_reader(
                io.BytesIO(data)
            ) as reader:
                return reader.read(MAX_OUTPUT + 1)
        except zstandard.ZstdError:
            raise ValueError("Invalid zstd data") from None
    raise ValueError("Unsupported encoding")


def decode(data: bytes, properties: dict) -> Decoded:
    chain = decoding_chain(properties)
    output = data
    for encoding in reversed(chain):
        try:
            output = decode_one(output, encoding)
            if len(output) > MAX_OUTPUT:
                return Decoded(data, chain, "Decoded body exceeds 8 MiB.")
        except (ValueError, OSError, EOFError, lzma.LZMAError):
            return Decoded(data, chain, f"Could not decode {encoding[:60]}.")
    return Decoded(output, chain)
