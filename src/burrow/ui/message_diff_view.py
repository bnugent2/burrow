"""Review the masked differences between two messages."""

from __future__ import annotations

import asyncio
import json

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Label, TextArea

from burrow.core.masking import MaskRule
from burrow.core.models import terminal_text
from burrow.query.engine import QueryMessage
from burrow.ui.message_diff import DEFAULT_IGNORED, message_diff


class MessageDiffScreen(ModalScreen[None]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(self, baseline: QueryMessage, selected: QueryMessage, rules: tuple[MaskRule, ...]):
        super().__init__()
        self.baseline = baseline
        self.selected = selected
        self.rules = rules

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tool-dialog"):
            yield Label("Message diff", classes="dialog-title")
            yield Label("Ignored fields (one JSON Pointer per line)")
            yield TextArea("\n".join(DEFAULT_IGNORED), id="diff-ignore")
            yield Label("", id="diff-status", markup=False)
            yield DataTable(id="diff-table", cursor_type="row")
            with Horizontal(classes="tool-actions"):
                yield Button("Apply", id="diff-apply", variant="primary")
                yield Button("Close", id="diff-close")

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Field", "Baseline", "Selected")
        self.query_one(DataTable).focus()
        self.refresh_diff()

    @on(Button.Pressed, "#diff-apply")
    @work(exclusive=True, group="message-diff")
    async def refresh_diff(self) -> None:
        ignored = tuple(
            line for line in self.query_one("#diff-ignore", TextArea).text.splitlines() if line
        )
        status = self.query_one("#diff-status", Label)
        table = self.query_one(DataTable)
        table.clear()
        try:
            result = await asyncio.to_thread(
                message_diff, self.baseline, self.selected, self.rules, ignored
            )
        except (ValueError, RecursionError) as error:
            status.update(str(error))
            return
        for change in result.changes:
            table.add_row(
                terminal_text(change["path"]),
                *(
                    terminal_text(json.dumps(change[key], ensure_ascii=False))
                    if key in change
                    else "(absent)"
                    for key in ("before", "after")
                ),
            )
        suffix = " · first 1,000 shown" if result.truncated else ""
        status.update(f"{len(result.changes):,} differences · payload {result.mode}{suffix}")

    @on(Button.Pressed, "#diff-close")
    def action_close(self) -> None:
        self.dismiss()
