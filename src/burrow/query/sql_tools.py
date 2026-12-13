"""Statement selection, token-preserving formatting and read-only query plans."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from functools import lru_cache

import duckdb

from burrow.query.engine import DEFAULT_MEMORY, QueryError, query_sandbox
from burrow.query.sql_completion import MAX_EDITOR_CHARS
from burrow.query.sql_diagnostics import sql_tokens, statements

_CLAUSES = frozenset(
    (
        "FROM",
        "WHERE",
        "GROUP",
        "HAVING",
        "QUALIFY",
        "ORDER",
        "LIMIT",
        "OFFSET",
        "UNION",
        "INTERSECT",
        "EXCEPT",
    )
)


@dataclass(frozen=True)
class SqlTarget:
    sql: str
    start: int
    end: int
    selected: bool = False

    def describe(self, document: str, newline: str) -> str:
        first = document.count(newline, 0, self.start) + 1
        last = document.count(newline, 0, self.end) + 1
        if first == last:
            previous_break = document.rfind(newline, 0, self.start)
            line_start = previous_break + len(newline) if previous_break >= 0 else 0
            location = f"line {first}, cols {self.start - line_start + 1}–{self.end - line_start}"
        else:
            location = f"lines {first}–{last}"
        kind = "Selection" if self.selected else "Statement"
        return f"{kind} · {location}"


@lru_cache(maxsize=2)
def statement_targets(sql: str) -> tuple[SqlTarget, ...]:
    return tuple(
        SqlTarget(statement, start, start + len(statement))
        for start, statement in statements(sql)
        if any(kind != duckdb.token_type.comment for _, kind in sql_tokens(statement))
    )


def query_target(sql: str, cursor: int, selection: tuple[int, int]) -> SqlTarget | None:
    start, end = sorted(selection)
    if start != end:
        fragment = sql[start:end]
        if text := fragment.strip():
            leading = len(fragment) - len(fragment.lstrip())
            return SqlTarget(text, start + leading, start + leading + len(text), True)
        return None
    last = None
    for target in statement_targets(sql):
        if (
            last is not None
            and last.end < cursor < target.start
            and ";" not in sql[last.end : cursor]
        ):
            return last
        last = target
        if cursor <= last.end:
            return last
    return last


def format_sql(sql: str, newline: str) -> str:
    """Start top-level clauses on separate lines while preserving SQL tokens."""
    if len(sql) > MAX_EDITOR_CHARS:
        raise QueryError("SQL is too long to format in the editor.")
    try:
        if not duckdb.extract_statements(sql):
            return sql
        offsets = sql_tokens(sql)
        pieces = []
        depth = 0
        for index, (start, kind) in enumerate(offsets):
            end = offsets[index + 1][0] if index + 1 < len(offsets) else len(sql)
            fragment = sql[start:end]
            lexeme = fragment.rstrip()
            if kind == duckdb.token_type.keyword:
                if (
                    depth == 0
                    and lexeme.upper() in _CLAUSES
                    and pieces
                    and pieces[-1][-1:].isspace()
                    and "\n" not in pieces[-1][len(pieces[-1].rstrip()) :]
                    and "\r" not in pieces[-1][len(pieces[-1].rstrip()) :]
                    and offsets[index - 1][1] != duckdb.token_type.comment
                    and pieces[-1].strip().casefold() != "as"
                ):
                    pieces[-1] = pieces[-1].rstrip() + newline
            elif kind == duckdb.token_type.operator:
                depth += int(lexeme in ("(", "[")) - int(lexeme in (")", "]"))
            pieces.append(fragment)
        formatted = sql[: offsets[0][0]] + "".join(pieces)
        duckdb.extract_statements(formatted)
        return formatted
    except duckdb.Error:
        raise QueryError("Fix the SQL syntax before formatting.") from None


def explain_sql(
    sql: str,
    *,
    memory_mb: int = DEFAULT_MEMORY,
    timeout: int = 30,
    cancelled: threading.Event | None = None,
) -> str:
    try:
        with query_sandbox(memory_mb, bind_only=True) as db:
            stopped = threading.Event()

            def interrupt() -> None:
                for _ in range(timeout * 20):
                    if stopped.wait(0.05):
                        return
                    if cancelled is not None and cancelled.is_set():
                        break
                db.interrupt()

            watcher = threading.Thread(target=interrupt, daemon=True)
            watcher.start()
            try:
                parsed = db.extract_statements(sql)
                if len(parsed) != 1 or parsed[0].type != duckdb.StatementType.SELECT:
                    raise QueryError("Choose one SELECT statement to explain.")
                if cancelled is not None and cancelled.is_set():
                    raise QueryError("Plan cancelled.")
                # Only a parsed SELECT reaches EXPLAIN. ANALYZE is never added.
                plan = db.execute("EXPLAIN\n" + parsed[0].query).fetchall()
                if cancelled is not None and cancelled.is_set():
                    raise QueryError("Plan cancelled.")
                return "\n\n".join(str(row[1]) for row in plan)
            finally:
                stopped.set()
                watcher.join()
    except duckdb.InterruptException:
        cancelled_plan = cancelled is not None and cancelled.is_set()
        raise QueryError("Plan cancelled." if cancelled_plan else "Plan timed out.") from None
    except duckdb.Error:
        raise QueryError("DuckDB could not plan this statement. Check SQL for details.") from None
