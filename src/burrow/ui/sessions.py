from __future__ import annotations

import asyncio
from typing import cast

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, ContentSwitcher, DataTable, Input, Label, Static
from textual.worker import Worker

from burrow.core.history import WINDOW, History, Session
from burrow.core.models import Delivery, terminal_text
from burrow.ui.widgets import ActivityLabel, Inspector, Question


class SessionsView(Vertical):
    def __init__(self) -> None:
        super().__init__(id="sessions")
        self.records: dict[int, Session] = {}
        self.selected: int | None = None
        self.opened: Session | None = None
        self.pages = [0]
        self.result_rows: list[tuple[int, Delivery]] = []
        self.result_query = ""
        self.has_more = False
        self.replayer: Worker | None = None
        self.deleting_all = False
        self.loaded_store: History | None = None

    @property
    def rabbit_app(self):
        from burrow.app import BurrowApp

        return cast(BurrowApp, self.app)

    def compose(self) -> ComposeResult:
        with Horizontal(classes="view-heading"):
            yield Label("Capture sessions", classes="view-title")
            yield Label("LOCAL HISTORY", classes="badge")
        with ContentSwitcher(initial="session-list", id="session-views"):
            with Vertical(id="session-list"):
                with Horizontal(classes="toolbar"):
                    yield Button(
                        "Open session", id="open-session", variant="primary", disabled=True
                    )
                    yield Button("Refresh", id="refresh-sessions")
                    yield Button("Delete", id="delete-session", disabled=True)
                    yield Button("Delete all", id="delete-all-sessions", disabled=True)
                with Horizontal(classes="split"):
                    with Vertical(classes="pane"):
                        yield Label("SAVED CAPTURES", classes="section")
                        yield DataTable(cursor_type="row", id="session-table")
                        yield Static(
                            "○  No saved sessions", id="no-sessions", classes="empty", markup=False
                        )
                    with Vertical(classes="pane"):
                        yield Label("SESSION DETAILS", classes="section")
                        with VerticalScroll(classes="detail-scroll"):
                            yield Static(
                                "Select a session to inspect or replay.",
                                id="session-detail",
                                classes="detail",
                                markup=False,
                            )
            with Vertical(id="session-review"):
                with Horizontal(classes="toolbar"):
                    yield Button("Back", id="back-sessions")
                    yield Input(placeholder="Search payloads or dataset=…", id="session-search")
                    yield Button("Replay", id="replay", variant="primary")
                yield Inspector(id="saved-inspector")
                with Horizontal(classes="toolbar pagination"):
                    yield Button("Previous", id="previous-page", disabled=True)
                    yield Button("Next", id="next-page", disabled=True)
        yield ActivityLabel("", id="session-summary", classes="summary", markup=False)

    def on_mount(self) -> None:
        table = self.query_one("#session-table", DataTable)
        table.add_column("ID", width=5)
        table.add_column("UTC start", width=11)
        table.add_column("Source", width=36)
        self.query_one("#session-table").display = False

    def show_summary(self, message: str, *, working: bool = False) -> None:
        label = self.query_one("#session-summary", ActivityLabel)
        if working:
            label.show_activity(message)
        else:
            label.update(message)

    @on(Button.Pressed, "#refresh-sessions")
    @work(exclusive=True, group="session-list")
    async def reload_sessions(self) -> None:
        if self.opened is not None or self.deleting_all:
            return
        self.show_summary("Loading local history…", working=True)
        try:
            history = await self.rabbit_app.history()
            if history is None:
                self.show_summary("Start with --database PATH to enable capture and local history.")
                return
            sessions = await asyncio.to_thread(history.sessions)
        except Exception as exc:
            self.show_summary(self.rabbit_app.error_text(exc))
            return
        if history is not self.rabbit_app.store:
            return
        self.loaded_store = history
        table = self.query_one("#session-table", DataTable)
        table.clear()
        self.records = {session.key: session for session in sessions}
        for session in sessions:
            table.add_row(
                str(session.key),
                session.started[5:16].replace("T", " "),
                terminal_text(session.label),
                key=str(session.key),
            )
        table.display = bool(sessions)
        self.query_one("#no-sessions").display = not sessions
        index = next(
            (index for index, session in enumerate(sessions) if session.key == self.selected), 0
        )
        table.move_cursor(row=index, animate=False)
        self.set_selection(sessions[index] if sessions else None)
        self.show_summary(f"{len(sessions):,} saved sessions  ·  Enter opens the selected capture")

    @on(DataTable.RowHighlighted, "#session-table")
    def select_saved(self, event: DataTable.RowHighlighted) -> None:
        key = event.row_key.value
        if key is not None:
            self.set_selection(self.records.get(int(key)))

    def set_selection(self, session: Session | None) -> None:
        self.selected = session.key if session else None
        self.query_one("#open-session", Button).disabled = session is None or self.deleting_all
        self.query_one("#delete-session", Button).disabled = (
            session is None or session.key == self.rabbit_app.stream.session_id or self.deleting_all
        )
        self.update_bulk_delete()
        self.query_one("#session-detail", Static).update(
            f"{terminal_text(session.label)}\n\nBroker  {terminal_text(session.broker)}\n"
            f"Start   {session.started[:19].replace('T', ' ')} UTC\n"
            f"Saved   {session.count:,} messages"
            if session
            else "Select a session to inspect or replay."
        )

    @on(DataTable.RowSelected, "#session-table")
    @on(Button.Pressed, "#open-session")
    def open_session(self) -> None:
        if self.selected is None or self.deleting_all:
            return
        self.opened = self.records[self.selected]
        self.query_one(Inspector).session_key = self.opened.key
        search = self.query_one(Input)
        search.value = ""
        self.pages = [0]
        self.query_one(ContentSwitcher).current = "session-review"
        search.focus(scroll_visible=False)
        self.load_page()

    @on(Button.Pressed, "#back-sessions")
    def back(self) -> None:
        self.stop_replay()
        self.opened = None
        inspector = self.query_one(Inspector)
        inspector.session_key = None
        inspector.set_messages([])
        self.query_one(ContentSwitcher).current = "session-list"
        self.reload_sessions()

    @on(Input.Changed)
    def change_query(self, event: Input.Changed) -> None:
        if self.opened is not None and event.value != self.result_query:
            self.stop_replay()
            self.pages = [0]
            self.load_page()

    @on(Button.Pressed, "#previous-page")
    def previous(self) -> None:
        if len(self.pages) > 1:
            self.stop_replay()
            self.pages.pop()
            self.load_page()

    @on(Button.Pressed, "#next-page")
    def next_page(self) -> None:
        if self.has_more and self.result_rows:
            self.stop_replay()
            self.pages.append(self.result_rows[-1][0])
            self.load_page()

    @work(exclusive=True, group="session-page")
    async def load_page(self) -> None:
        if self.opened is None:
            return
        key = self.opened.key
        query = self.query_one(Input).value
        self.query_one("#next-page", Button).disabled = True
        self.query_one("#previous-page", Button).disabled = True
        self.query_one("#replay", Button).disabled = True
        self.show_summary("Searching saved messages…", working=True)
        try:
            await self.fetch_page(key, query)
        except Exception as exc:
            self.show_summary(self.rabbit_app.error_text(exc))

    async def fetch_page(self, key: int, query: str) -> None:
        history = await self.rabbit_app.history()
        if history is None:
            return
        rows = await asyncio.to_thread(history.page, key, after=self.pages[-1], query=query)
        if self.opened is None or self.opened.key != key:
            return
        self.result_query = query
        self.result_rows = rows[:WINDOW]
        self.has_more = len(rows) > WINDOW
        inspector = self.query_one(Inspector)
        inspector.set_messages([(str(key), delivery) for key, delivery in self.result_rows])
        if self.result_rows:
            inspector.table.move_cursor(row=0, animate=False)
        self.query_one("#next-page", Button).disabled = not self.has_more
        self.query_one("#previous-page", Button).disabled = len(self.pages) == 1
        self.query_one("#replay", Button).disabled = not self.result_rows
        self.show_summary(
            f"Session {key}  ·  Page {len(self.pages)}  ·  {len(self.result_rows):,} messages"
        )

    @on(Button.Pressed, "#replay")
    def toggle_replay(self) -> None:
        if self.replayer is not None and not self.replayer.is_finished:
            self.stop_replay()
        elif self.opened is not None and self.result_rows:
            self.replayer = self.play(self.opened.key, self.result_query)

    def stop_replay(self) -> None:
        if self.replayer is not None and not self.replayer.is_finished:
            self.replayer.cancel()

    @work(group="replay", exclusive=True)
    async def play(self, key: int, query: str) -> None:
        button = self.query_one("#replay", Button)
        table = self.query_one(Inspector).table
        button.label = "Stop replay"
        try:
            # Replay the selected search from its start at a readable fixed pace.
            self.pages = [0]
            await self.fetch_page(key, query)
            while self.result_rows:
                for index in range(len(self.result_rows)):
                    table.move_cursor(row=index, animate=False)
                    self.show_summary(
                        f"Replaying locally  ·  Page {len(self.pages)}  ·  "
                        f"Message {index + 1:,} of {len(self.result_rows):,}"
                    )
                    await asyncio.sleep(0.35)
                if not self.has_more:
                    break
                self.pages.append(self.result_rows[-1][0])
                await self.fetch_page(key, query)
            self.show_summary("Local replay complete.")
        except asyncio.CancelledError:
            self.show_summary("Local replay stopped.")
            raise
        except Exception as exc:
            self.show_summary(self.rabbit_app.error_text(exc))
        finally:
            button.label = "Replay"

    @on(Button.Pressed, "#delete-session")
    def confirm_delete(self) -> None:
        key = self.selected
        if key is None or key == self.rabbit_app.stream.session_id or self.deleting_all:
            return
        self.app.push_screen(
            Question(
                "Delete saved session?",
                f"Session {key} and its captured messages will be deleted from local history.",
                "Delete session",
            ),
            lambda confirmed: self.delete(key) if confirmed else None,
        )

    @work
    async def delete(self, key: int) -> None:
        try:
            history = await self.rabbit_app.history()
            if history is not None and key != self.rabbit_app.stream.session_id:
                await asyncio.to_thread(history.delete, key)
                self.app.notify(f"Session {key} deleted")
                self.reload_sessions()
                self.rabbit_app.restore_history(refresh=True)
        except Exception as exc:
            self.app.notify(self.rabbit_app.error_text(exc), severity="error")

    def can_delete_all(self) -> bool:
        stream = self.rabbit_app.stream
        return (
            bool(self.records)
            and not self.deleting_all
            and self.opened is None
            and self.rabbit_app.store is not None
            and self.loaded_store is self.rabbit_app.store
            and stream.state not in {"Live", "Connecting", "Stopping", "Loading history"}
            and stream.session_id is None
        )

    def update_bulk_delete(self) -> None:
        button = self.query_one("#delete-all-sessions", Button)
        button.disabled = not self.can_delete_all()
        button.tooltip = (
            "Permanently delete all sessions in the current database."
            if not button.disabled
            else "Bulk deletion is unavailable during an active capture."
        )

    @on(Button.Pressed, "#delete-all-sessions")
    def confirm_delete_all(self) -> None:
        if not self.can_delete_all():
            return
        store = self.rabbit_app.store
        through = max(self.records)
        count = len(self.records)

        def confirmed(accept: bool | None) -> None:
            if accept and self.can_delete_all() and self.rabbit_app.store is store:
                self.deleting_all = True
                self.set_selection(self.records.get(self.selected or 0))
                self.delete_all(through)

        self.app.push_screen(
            Question(
                "Delete all saved sessions?",
                f"Permanently delete {count:,} saved sessions and their messages from this local "
                "database. Messages on RabbitMQ are unaffected.",
                "Delete all",
            ),
            confirmed,
        )

    @work
    async def delete_all(self, through: int) -> None:
        self.show_summary("Deleting saved sessions…", working=True)
        count = None
        try:
            history = await self.rabbit_app.history()
            if history is None:
                raise RuntimeError("No capture database.")
            count = await asyncio.to_thread(history.delete_all, through=through)
        except Exception as exc:
            self.show_summary(self.rabbit_app.error_text(exc))
        else:
            self.records.clear()
            self.rabbit_app.stream.reset()
            self.app.notify(f"Deleted {count:,} saved sessions.")
        finally:
            self.deleting_all = False
            self.set_selection(self.records.get(self.selected or 0))
        if count is not None:
            self.reload_sessions()
            self.rabbit_app.restore_history(refresh=True)
