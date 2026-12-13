"""Run a single masked MCP query in an isolated worker process."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from burrow.agent.tools import (
    MAX_CAPTURE_BYTES,
    MAX_SESSION_ROWS,
    AgentError,
    capture_size,
    encode,
    page,
)
from burrow.core.history import History
from burrow.core.masking import MaskRule
from burrow.query.engine import QueryError, QueryMessage, run_query, saved_messages
from burrow.query.export import export_result


def bounded_session(messages: Iterator[QueryMessage]) -> Iterator[QueryMessage]:
    size = 0
    for index, message in enumerate(messages):
        size += capture_size(message.delivery)
        if size > MAX_CAPTURE_BYTES or index >= MAX_SESSION_ROWS:
            raise AgentError("The saved capture exceeds the MCP query input limit.")
        yield message


def run(request: dict) -> dict:
    history = History(Path(request["database"]), read_only=True)
    rules = tuple(MaskRule(**rule) for rule in request["rules"])
    with closing(saved_messages(history, request["session"])) as messages:
        try:
            result = run_query(
                bounded_session(messages),
                request["sql"],
                rules,
                max_rows=request["max_rows"],
                timeout=request["timeout"],
                memory_mb=request["memory_mb"],
            )
        except QueryError:
            raise AgentError(
                "SQL failed. Use one read-only SELECT against messages within the query limits."
            ) from None
    if request["export"]:
        if result.truncated:
            raise AgentError("Narrow the query before exporting a result over the MCP limits.")
        rows = export_result(
            Path(request["export"]),
            result.columns,
            result.types,
            result.rows,
            check=lambda: None,
            memory_mb=request["memory_mb"],
        )
        return {"rows": rows}
    if len(encode([result.columns, result.types])) > 8192:
        raise AgentError("Select fewer columns or shorten column aliases.")
    offset = request["offset"]
    return page(
        result.rows[offset:],
        request["limit"],
        offset,
        columns=result.columns,
        types=result.types,
        truncated=result.truncated,
    )


def main() -> None:
    try:
        result = run(json.load(sys.stdin))
    except AgentError as exc:
        result = {"error": str(exc)}
    print(encode(result))


if __name__ == "__main__":
    main()
