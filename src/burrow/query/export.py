"""Write a user-selected query result outside the query connection."""

from __future__ import annotations

import csv
import json
import math
import os
import tempfile
from collections.abc import Callable, Iterable
from itertools import batched
from pathlib import Path
from typing import Any

import duckdb

from burrow.query.engine import QueryError

PARQUET_TYPES = {
    "BOOLEAN",
    "TINYINT",
    "SMALLINT",
    "INTEGER",
    "BIGINT",
    "HUGEINT",
    "UTINYINT",
    "USMALLINT",
    "UINTEGER",
    "UBIGINT",
    "FLOAT",
    "DOUBLE",
    "DATE",
    "TIME",
    "TIMESTAMP",
    "TIMESTAMP WITH TIME ZONE",
    "VARCHAR",
    "JSON",
    "BLOB",
}


def csv_cell(value: Any, neutralise: bool) -> Any:
    if (
        neutralise
        and isinstance(value, str)
        and (
            value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))
        )
    ):
        return "'" + value
    return value


def unique_headers(names: tuple[str, ...]) -> list[str]:
    used = set()
    headers = []
    for name in names:
        new = name or "column"
        counter = 2
        while new.casefold() in used:
            new = f"{name or 'column'}_{counter}"
            counter += 1
        used.add(new.casefold())
        headers.append(new)
    return headers


def json_value(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {str(key): json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_value(item) for item in value]
    return value


def export_result(
    path: Path,
    names: tuple[str, ...],
    types: tuple[str, ...],
    rows: Iterable[tuple[Any, ...]],
    *,
    check: Callable[[], None],
    csv_safe: bool = True,
    memory_mb: int = 512,
) -> int:
    kind = path.suffix.casefold()
    if kind not in {".csv", ".jsonl", ".parquet"}:
        raise QueryError("Choose a .csv, .jsonl or .parquet file.")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    file, temporary = tempfile.mkstemp(prefix=".burrow-query-", dir=path.parent)
    os.close(file)
    stage = Path(temporary)
    headers = unique_headers(names)
    count = 0
    try:
        if kind == ".parquet":
            parquet_types = [kind if kind in PARQUET_TYPES else "VARCHAR" for kind in types]
            column_defs = ", ".join(
                '"' + name.replace('"', '""') + '" ' + kind
                for name, kind in zip(headers, parquet_types, strict=True)
            )
            loaders = ", ".join(f"unnest(?::{kind}[])" for kind in parquet_types)
            with duckdb.connect(
                config={"memory_limit": f"{memory_mb}MB", "temp_directory": ""}
            ) as db:
                db.execute(f"CREATE TABLE query_export ({column_defs})")
                for batch in batched(rows, 64, strict=False):
                    check()
                    db.execute(
                        f"INSERT INTO query_export SELECT {loaders}",
                        [
                            [
                                str(row[i]) if types[i] != kind and row[i] is not None else row[i]
                                for row in batch
                            ]
                            for i, kind in enumerate(parquet_types)
                        ],
                    )
                    count += len(batch)
                db.execute("COPY query_export TO ? (FORMAT PARQUET)", [str(stage)])
        else:
            with stage.open("w", encoding="utf-8", newline="") as output:
                writer = csv.writer(output) if kind == ".csv" else None
                if writer:
                    writer.writerow([csv_cell(name, csv_safe) for name in headers])
                for row in rows:
                    check()
                    if writer:
                        writer.writerow([csv_cell(value, csv_safe) for value in row])
                    else:
                        values = [
                            json.loads(value)
                            if column_type == "JSON" and value is not None
                            else value
                            for column_type, value in zip(types, row, strict=True)
                        ]
                        output.write(
                            json.dumps(
                                json_value(dict(zip(headers, values, strict=True))), default=str
                            )
                            + "\n"
                        )
                    count += 1
        check()
        os.link(stage, path)
        return count
    except duckdb.Error:
        raise QueryError(
            "Could not encode the Parquet result within the query memory budget."
        ) from None
    finally:
        stage.unlink(missing_ok=True)
