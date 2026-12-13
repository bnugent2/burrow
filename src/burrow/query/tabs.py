"""Editor tab strip and private draft persistence."""

from __future__ import annotations

import asyncio
import threading
from dataclasses import asdict
from pathlib import Path

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Button, Input, Label, Tab, Tabs

from burrow.core.config import write_private
from burrow.core.models import terminal_text
from burrow.query.drafts import MAX_TABS, QueryDraft, load_drafts
from burrow.ui.widgets import Question


class RenameQueryTab(ModalScreen[str]):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, title: str) -> None:
        super().__init__()
        self.heading = title

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Rename query tab", classes="dialog-title")
            yield Input(self.heading, id="query-tab-title", max_length=80)
            yield Button("Rename", id="query-tab-confirm", variant="primary")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    @on(Input.Submitted)
    @on(Button.Pressed, "#query-tab-confirm")
    def submit(self) -> None:
        if title := self.query_one(Input).value.strip():
            self.dismiss(title)

    def action_cancel(self) -> None:
        self.dismiss()


class QueryTabs(Horizontal):
    class Activated(Message):
        def __init__(self, draft: QueryDraft) -> None:
            super().__init__()
            self.draft = draft

    class Status(Message):
        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    def __init__(self) -> None:
        super().__init__(id="query-tab-strip")
        self.active_draft = QueryDraft()
        self.drafts = [self.active_draft]
        self.draft_path: Path | None = None
        self.restore_enabled = True
        self.revision = 0
        self.saved_revision = 0
        self.save_timer: Timer | None = None
        self.save_lock = threading.Lock()
        self.tabs_lock = asyncio.Lock()
        self.rebuilding = False

    def compose(self) -> ComposeResult:
        yield Tabs(self.tab(self.active_draft), id="query-tabs")
        yield Button("+", id="query-tab-new", tooltip="New SQL tab")
        yield Button("Rename", id="query-tab-rename")
        yield Button("Close", id="query-tab-close")

    @staticmethod
    def label(draft: QueryDraft) -> Text:
        return Text(terminal_text(draft.title)[:24] + (" *" if draft.dirty else ""))

    def tab(self, draft: QueryDraft) -> Tab:
        return Tab(self.label(draft), id=draft.key)

    def start(self, path: Path, *, enabled: bool) -> None:
        self.restore_enabled = enabled
        if self.draft_path is None:
            self.draft_path = path
            if enabled:
                self.restore(path)

    @work
    async def restore(self, path: Path) -> None:
        try:
            drafts, selected = await asyncio.to_thread(load_drafts, path)
        except OSError, ValueError, KeyError, TypeError:
            self.post_message(
                self.Status("Could not restore SQL tabs. Check the local draft file.")
            )
            return
        if not drafts or not self.restore_enabled:
            return
        async with self.tabs_lock:
            tabs = self.query_one(Tabs)
            if self.revision:
                for draft in drafts[: MAX_TABS - len(self.drafts)]:
                    self.drafts.append(draft)
                    await tabs.add_tab(self.tab(draft))
                self.changed()
            else:
                self.rebuilding = True
                try:
                    await tabs.clear()
                    self.drafts = drafts
                    for draft in drafts:
                        await tabs.add_tab(self.tab(draft))
                    tabs.active = drafts[selected].key
                    self.active_draft = drafts[selected]
                    self.post_message(self.Activated(self.active_draft))
                finally:
                    self.rebuilding = False

    def changed(self, draft: QueryDraft | None = None) -> None:
        if draft is not None and (tab := self.query_one(Tabs).get_tab(draft.key)) is not None:
            tab.label = self.label(draft)
        self.revision += 1
        if self.save_timer is not None:
            self.save_timer.stop()
        if self.restore_enabled and self.draft_path is not None:
            self.save_timer = self.set_timer(0.35, self.flush)

    async def flush(self) -> None:
        path = self.draft_path
        if path is None or not self.restore_enabled or self.revision <= self.saved_revision:
            return
        state = {
            "tabs": [asdict(draft) for draft in self.drafts],
            "active": self.drafts.index(self.active_draft),
        }
        try:
            await asyncio.to_thread(self.write_drafts, path, self.revision, state)
        except OSError:
            if self.is_mounted:
                self.post_message(
                    self.Status("Could not save SQL drafts. Check the local draft path.")
                )

    def write_drafts(self, path: Path, revision: int, data: dict) -> None:
        with self.save_lock:
            if revision > self.saved_revision:
                write_private(path, data)
                self.saved_revision = revision

    @on(Tabs.TabActivated, "#query-tabs")
    def activated(self, event: Tabs.TabActivated) -> None:
        if (
            self.rebuilding
            or event.tab.id != event.tabs.active
            or event.tab.id == self.active_draft.key
        ):
            return
        draft = next((item for item in self.drafts if item.key == event.tab.id), None)
        if draft is not None:
            self.active_draft = draft
            self.post_message(self.Activated(draft))
            self.changed()

    @on(Button.Pressed, "#query-tab-new")
    @work
    async def new_tab(self) -> None:
        used = {draft.title for draft in self.drafts}
        number = next(number for number in range(1, MAX_TABS + 2) if f"Query {number}" not in used)
        await self.open_draft(QueryDraft(f"Query {number}", sql="", saved_sql="", layout_sql=""))

    async def open_draft(self, draft: QueryDraft) -> None:
        async with self.tabs_lock:
            if len(self.drafts) >= MAX_TABS:
                self.post_message(
                    self.Status(f"Close a query tab before opening more than {MAX_TABS}.")
                )
                return
            self.drafts.append(draft)
            tabs = self.query_one(Tabs)
            await tabs.add_tab(self.tab(draft))
            tabs.active = draft.key

    @on(Button.Pressed, "#query-tab-rename")
    def rename(self) -> None:
        draft = self.active_draft

        def renamed(title: str | None) -> None:
            if title is not None and draft in self.drafts:
                draft.title = title
                self.changed(draft)

        self.app.push_screen(RenameQueryTab(draft.title), renamed)

    @on(Button.Pressed, "#query-tab-close")
    def close(self) -> None:
        draft = self.active_draft
        if not draft.dirty:
            self.remove(draft)
            return

        def confirmed(accept: bool | None) -> None:
            if accept:
                self.remove(draft)

        self.app.push_screen(
            Question(
                "Close unsaved query?",
                f"Discard the draft in {terminal_text(draft.title)}?",
                "Close tab",
            ),
            confirmed,
        )

    @work
    async def remove(self, draft: QueryDraft) -> None:
        async with self.tabs_lock:
            if draft not in self.drafts:
                return
            tabs = self.query_one(Tabs)
            if len(self.drafts) == 1:
                initial = QueryDraft()
                self.drafts.append(initial)
                await tabs.add_tab(self.tab(initial))
            await tabs.remove_tab(draft.key)
            self.drafts.remove(draft)
            if self.active_draft is draft:
                next_draft = next(
                    (item for item in self.drafts if item.key == tabs.active), self.drafts[0]
                )
                self.active_draft = next_draft
                tabs.active = next_draft.key
                self.post_message(self.Activated(next_draft))
            self.changed()
