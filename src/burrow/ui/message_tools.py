from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label

from burrow.core.models import Source, terminal_text


class SourceTools(ModalScreen[tuple[str, int]]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(
        self, source: Source, *, writable: bool, can_publish: bool, can_snapshot: bool
    ) -> None:
        super().__init__()
        self.source = source
        self.writable = writable
        self.can_publish = can_publish
        self.can_snapshot = can_snapshot

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Source tools", classes="dialog-title")
            yield Label(terminal_text(self.source.label), markup=False)
            yield Button("Routing and policies", id="diagnose")
            yield Button("Publish test message", id="publish", disabled=not self.can_publish)
            if self.source.kind == "Queue":
                with Horizontal(classes="tool-actions"):
                    yield Button("Watch bindings", id="watch", disabled=not self.writable)
                    yield Button("Dead letters", id="dead-letters")
                yield Input(
                    "20", type="integer", id="snapshot-limit", tooltip="Maximum 100 messages"
                )
                yield Button("Snapshot and requeue", id="snapshot", disabled=not self.can_snapshot)
                yield Label("", id="tool-error", markup=False)
            yield Button("Close", id="tools-close")

    @on(Button.Pressed)
    def choose(self, event: Button.Pressed) -> None:
        choice = event.button.id
        if choice == "tools-close":
            self.dismiss()
        elif choice == "snapshot":
            try:
                limit = int(self.query_one("#snapshot-limit", Input).value)
                if not 1 <= limit <= 100:
                    raise ValueError
            except ValueError:
                self.query_one("#tool-error", Label).update("Use a limit from 1 to 100.")
            else:
                self.dismiss((choice, limit))
        elif choice is not None:
            self.dismiss((choice, 0))

    def action_close(self) -> None:
        self.dismiss()


class MessageTools(ModalScreen[str]):
    BINDINGS = [("escape", "close", "Close")]

    def __init__(
        self, *, can_publish: bool, bookmark: bool, can_decode: bool, can_compare: bool = False
    ) -> None:
        super().__init__()
        self.can_publish = can_publish
        self.bookmark = bookmark
        self.can_decode = can_decode
        self.can_compare = can_compare

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Message tools", classes="dialog-title")
            with Horizontal(classes="tool-actions"):
                yield Button("Decoded", id="decoded")
                yield Button("Raw hex", id="hex")
                yield Button("Protobuf", id="protobuf", disabled=not self.can_decode)
            yield Button("Copy payload", id="copy")
            yield Button("Remove bookmark" if self.bookmark else "Add bookmark", id="bookmark")
            yield Button("Next visible bookmark", id="next-bookmark")
            yield Button("Publish a copy", id="publish-copy", disabled=not self.can_publish)
            with Horizontal(classes="tool-actions"):
                yield Button("Pin baseline", id="pin-baseline")
                yield Button("Compare", id="compare-message", disabled=not self.can_compare)
            yield Button("Close", id="tools-close")

    @on(Button.Pressed)
    def choose(self, event: Button.Pressed) -> None:
        self.dismiss(None if event.button.id == "tools-close" else event.button.id)

    def action_close(self) -> None:
        self.dismiss()
