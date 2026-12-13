"""The workbench editor and its cursor-anchored completion menu."""

from __future__ import annotations

from importlib.util import find_spec

from rich.segment import Segment
from rich.text import Text
from textual import events, on
from textual.binding import Binding
from textual.geometry import Offset
from textual.message import Message
from textual.strip import Strip
from textual.widgets import OptionList, TextArea
from textual.widgets.option_list import Option

from burrow.core.models import terminal_text
from burrow.query.sql_completion import CompletionList, JsonField, completions
from burrow.query.sql_diagnostics import SqlIssue


class CompletionPopup(OptionList, can_focus=False):
    """Keep the keyboard in the editor while the popup is open."""


class SqlEditor(TextArea):
    BINDINGS = [Binding("f4", "complete", "Complete")]
    COMPONENT_CLASSES = {"sql-editor--error", "sql-editor--warning"}

    class FieldsRequested(Message):
        """Ask the workbench for field metadata for its current source."""

    def __init__(self, sql: str) -> None:
        super().__init__(sql, id="query-sql", show_line_numbers=True)
        self.match_cursor_bracket = True
        self.automatic_completion = True
        self.fields: tuple[JsonField, ...] = ()
        self._manual_completion = False
        self._result: CompletionList | None = None
        self._completion_context: tuple[str, int] | None = None
        self._accepted_text: str | None = None
        self._waiting_for_fields = False
        self.issue_lines: dict[int, list[tuple[int, int, bool]]] = {}

    @property
    def popup(self) -> CompletionPopup:
        assert self.parent is not None  # noqa: S101 - the popup shares the editor's parent
        return self.parent.query_one(CompletionPopup)

    def on_mount(self) -> None:
        if find_spec("tree_sitter") is not None and find_spec("tree_sitter_sql") is not None:
            self.language = "sql"
        self.watch(self, "scroll_x", self.place_popup, init=False)
        self.watch(self, "scroll_y", self.place_popup, init=False)

    def action_complete(self) -> None:
        self._manual_completion = True
        self.refresh_popup()

    def on_key(self, event: events.Key) -> None:
        if event.key in {"ctrl+space", "ctrl+at", "ctrl+@"}:
            self.action_complete()
        elif not self.popup.display:
            return
        elif event.key == "up":
            self.popup.action_cursor_up()
        elif event.key == "down":
            self.popup.action_cursor_down()
        elif event.key in {"tab", "enter"}:
            if self.popup.highlighted is not None:
                self.accept_completion(self.popup.highlighted)
        elif event.key == "escape":
            self.dismiss_completion()
        else:
            return
        event.stop()
        event.prevent_default()

    @on(TextArea.Changed)
    def editor_changed(self) -> None:
        if not self.has_focus:
            return
        if self._accepted_text is not None:
            accepted, self._accepted_text = self._accepted_text, None
            if self.text == accepted:
                return
        if self.automatic_completion or self._manual_completion:
            self.refresh_popup()
        else:
            self.dismiss_completion()

    @on(TextArea.SelectionChanged)
    def selection_changed(self) -> None:
        if self.popup.display:
            self.refresh_popup()

    def on_blur(self) -> None:
        self.dismiss_completion()

    def update_fields(self, fields: tuple[JsonField, ...]) -> None:
        self.fields = fields
        if self.has_focus and (self.popup.display or self._waiting_for_fields):
            self.refresh_popup(request_fields=False)

    def dismiss_completion(self) -> None:
        self._manual_completion = False
        self._completion_context = None
        self._result = None
        self._waiting_for_fields = False
        self.popup.display = False

    def offset_in_sql(self) -> int:
        return self.offset_at(self.cursor_location)

    def offset_at(self, location: tuple[int, int]) -> int:
        row, column = location
        return (
            sum(len(self.document[index]) for index in range(row))
            + row * len(self.document.newline)
            + column
        )

    def refresh_popup(self, *, request_fields: bool = True) -> None:
        if not self.selection.is_empty:
            self.dismiss_completion()
            return
        sql, offset = self.text, self.offset_in_sql()
        result = completions(sql, offset, self.fields, manual=self._manual_completion)
        self._waiting_for_fields = result.json_column is not None
        if self._waiting_for_fields and request_fields:
            self.post_message(self.FieldsRequested())
        if result.options:
            context = (sql, offset)
            if result != self._result or context != self._completion_context:
                self._result = result
                self._completion_context = context
                self.popup.set_options(
                    Option(
                        Text.assemble(
                            terminal_text(option.label),
                            (" · " + option.kind, "dim"),
                        )
                    )
                    for option in result.options
                )
                self.popup.highlighted = 0
            self.popup.display = True
            self.place_popup()
            self.call_after_refresh(self.place_popup)
        else:
            self.popup.display = False
            self._result = None

    @on(events.Resize)
    def place_popup(self) -> None:
        if not self.popup.display:
            return
        width, height = self.screen.size
        menu_width = min(48, width)
        menu_height = min(self.popup.option_count + 2, max(3, height // 2))
        cursor_x, cursor_y = self.cursor_screen_offset
        cursor_y = max(self.content_region.y, min(cursor_y, self.content_region.bottom - 1))
        menu_y = (
            cursor_y + 1 if cursor_y + menu_height + 1 <= height else max(0, cursor_y - menu_height)
        )
        self.popup.absolute_offset = Offset(max(0, min(cursor_x, width - menu_width)), menu_y)
        self.popup.styles.width = menu_width
        self.popup.styles.height = menu_height

    def accept_completion(self, index: int) -> None:
        result = self._result
        if result is None or self._completion_context != (self.text, self.offset_in_sql()):
            self.dismiss_completion()
            return
        sql = self.text

        if not 0 <= index < len(result.options):
            return
        insertion = result.options[index].insertion
        self.dismiss_completion()
        self._accepted_text = sql[: result.start] + insertion + sql[result.end :]
        self.replace(
            insertion,
            self.sql_location(result.start),
            self.sql_location(result.end),
            maintain_selection_offset=False,
        )

    def sql_location(self, offset: int) -> tuple[int, int]:
        before = self.text[:offset]
        newline = self.document.newline
        return before.count(newline), len(before.rsplit(newline, 1)[-1])

    def set_issues(self, issues: tuple[SqlIssue, ...]) -> None:
        lines: dict[int, list[tuple[int, int, bool]]] = {}
        for issue in issues:
            first, start = self.sql_location(issue.start)
            last, end = self.sql_location(issue.end)
            for row in range(first, last + 1):
                left = start if row == first else 0
                right = end if row == last else len(self.document[row])
                lines.setdefault(row, []).append((left, right, issue.warning))
        self.issue_lines = lines
        # Textual caches rendered strips, including the custom get_line spans.
        self._line_cache.clear()
        self.refresh()

    def get_line(self, line_index: int) -> Text:
        line = super().get_line(line_index)
        for start, end, warning in self.issue_lines.get(line_index, ()):
            component = "sql-editor--warning" if warning else "sql-editor--error"
            line.stylize(self.get_component_rich_style(component), start, end)
        return line

    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        offset = y + self.scroll_offset.y
        if (
            not self.issue_lines
            or not self.show_line_numbers
            or offset >= self.wrapped_document.height
        ):
            return strip
        row, column = self.wrapped_document.offset_to_location(Offset(0, offset))
        issues = self.issue_lines.get(row)
        if column or not issues:
            return strip
        warning = all(problem[2] for problem in issues)
        component = "sql-editor--warning" if warning else "sql-editor--error"
        marker = Strip([Segment("?" if warning else "!", self.get_component_rich_style(component))])
        return Strip.join(
            [strip.crop(0, self.gutter_width - 2), marker, strip.crop(self.gutter_width - 1)]
        )
