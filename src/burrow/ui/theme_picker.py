from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, cast

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, OptionList
from textual.widgets.option_list import Option

from burrow.ui.theme import ALL_THEMES, SYSTEM_THEME, THEME_GROUPS, THEME_LABELS, THEME_VARIANTS

if TYPE_CHECKING:
    from burrow.app import BurrowApp


def theme_label(choice: str, system_theme: str) -> str:
    if choice == SYSTEM_THEME:
        return f"System (auto, currently {THEME_VARIANTS[system_theme].lower()})"
    return THEME_LABELS[choice]


class ThemePicker(ModalScreen[str]):
    BINDINGS = [Binding("escape", "cancel", "Revert", priority=True)]

    def __init__(self, selected: str) -> None:
        super().__init__()
        self.initial = selected
        self.before = ""
        self.variant = "All"
        self.confirmed = False

    @property
    def burrow(self) -> BurrowApp:
        return cast("BurrowApp", self.app)

    def compose(self) -> ComposeResult:
        with Vertical(id="theme-picker", classes="dialog"):
            yield Label("Choose a theme", classes="dialog-title")
            with Horizontal(classes="toolbar"):
                yield Input(placeholder="Filter themes", id="theme-search")
                yield Button("All", id="theme-variant", tooltip="Cycle All, Light, Dark")
            yield OptionList(id="theme-options")
            yield Label("Arrows Preview   Enter Choose   Esc Revert", id="theme-keys", markup=False)

    def on_mount(self) -> None:
        self.before = self.burrow.theme_choice
        self.rebuild(self.initial)
        self.query_one(OptionList).focus()

    def refresh_system_label(self) -> None:
        self.query_one(OptionList).replace_option_prompt(
            SYSTEM_THEME, theme_label(SYSTEM_THEME, self.burrow.system_theme)
        )

    def rebuild(self, selected: str | None = None) -> None:
        query = self.query_one(Input).value.strip().casefold()
        try:
            "☀☾■".encode(getattr(sys.__stdout__, "encoding", None) or "ascii")
            unicode = os.getenv("TERM") != "dumb"
        except UnicodeError:
            unicode = False
        items = [Option(theme_label(SYSTEM_THEME, self.burrow.system_theme), id=SYSTEM_THEME)]
        themes = {theme.name: theme for theme in ALL_THEMES}
        for group in THEME_GROUPS:
            for name in group:
                label = THEME_LABELS[name]
                variant = THEME_VARIANTS[name]
                if (
                    self.variant not in ("All", variant)
                    or query not in f"{label} {variant} {name}".casefold()
                ):
                    continue
                icon = (
                    ("☀" if variant == "Light" else "☾")
                    if unicode
                    else ("+" if variant == "Light" else "-")
                )
                sample = Text()
                sample.append("■ " if unicode else "# ", style=themes[name].primary)
                sample.append(f"{label}  {icon} {variant}")
                items.append(Option(sample, id=name))
        options = self.query_one(OptionList)
        options.clear_options().add_options(items)
        ids = [item.id for item in items]
        options.highlighted = (
            ids.index(selected) if selected in ids else int(bool(query) and len(ids) > 1)
        )

    @on(Input.Changed, "#theme-search")
    def filter_themes(self) -> None:
        self.rebuild()

    @on(Button.Pressed, "#theme-variant")
    def cycle_variant(self, event: Button.Pressed) -> None:
        variants = ("All", "Light", "Dark")
        self.variant = variants[(variants.index(self.variant) + 1) % len(variants)]
        event.button.label = self.variant
        self.rebuild()
        self.query_one(OptionList).focus()

    @on(OptionList.OptionHighlighted)
    def preview(self, event: OptionList.OptionHighlighted) -> None:
        options = self.query_one(OptionList)
        if (
            event.option_id is not None
            and options.highlighted is not None
            and options.get_option_at_index(options.highlighted).id == event.option_id
        ):
            self.burrow.set_theme_choice(event.option_id)

    @on(OptionList.OptionSelected)
    @on(Input.Submitted, "#theme-search")
    def choose(self) -> None:
        options = self.query_one(OptionList)
        if options.highlighted is not None:
            choice = options.get_option_at_index(options.highlighted).id
            if choice is not None:
                self.confirmed = True
                self.burrow.set_theme_choice(choice)
                self.dismiss(choice)

    def action_cancel(self) -> None:
        self.dismiss()

    def on_unmount(self) -> None:
        if not self.confirmed and self.before:
            self.burrow.set_theme_choice(self.before)
