"""Private workbench tab state, independent of the running query and its results."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

from burrow.query.builder import BuilderSpec, load_builder
from burrow.query.engine import DEFAULT_SQL, ResultLayout

MAX_TABS = 32


@dataclass
class QueryDraft:
    title: str = "Query 1"
    sql: str = DEFAULT_SQL
    saved_sql: str = DEFAULT_SQL
    cursor: int = 0
    layout: ResultLayout = ResultLayout()
    layout_sql: str = DEFAULT_SQL
    key: str = field(default_factory=lambda: f"query-tab-{uuid4().hex}")
    builder: BuilderSpec | None = None

    @property
    def dirty(self) -> bool:
        return self.sql != self.saved_sql


def load_drafts(path: Path) -> tuple[list[QueryDraft], int]:
    if not path.exists():
        return [], 0
    state = json.loads(path.read_text(encoding="utf-8"))
    raw, active = state["tabs"], state["active"]
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_TABS:
        raise ValueError("Invalid number of tabs.")
    if type(active) is not int or not 0 <= active < len(raw):
        raise ValueError("Invalid active tab.")
    tabs = []
    for item in raw:
        title, sql, saved, layout_sql = (
            item[key] for key in ("title", "sql", "saved_sql", "layout_sql")
        )
        if (
            not all(isinstance(value, str) for value in (title, sql, saved, layout_sql))
            or not 1 <= len(title) <= 80
        ):
            raise ValueError("Invalid tab text.")
        cursor = item["cursor"]
        if type(cursor) is not int or not 0 <= cursor <= len(sql):
            raise ValueError("Invalid caret position.")
        layout = item["layout"]
        if (
            not isinstance(layout["columns"], list)
            or any(type(value) is not int or value < 1 for value in layout["columns"])
            or any(
                type(layout[key]) is not int or layout[key] < 0 for key in ("sort", "filter_column")
            )
            or type(layout["descending"]) is not bool
            or not isinstance(layout["contains"], str)
        ):
            raise ValueError("Invalid query layout.")
        tabs.append(
            QueryDraft(
                title,
                sql,
                saved,
                cursor,
                ResultLayout(
                    tuple(layout["columns"]),
                    layout["sort"],
                    layout["descending"],
                    layout["filter_column"],
                    layout["contains"],
                ),
                layout_sql,
                builder=load_builder(item.get("builder")),
            )
        )
    return tabs, active
