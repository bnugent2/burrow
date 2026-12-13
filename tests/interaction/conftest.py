"""Shared lightweight harnesses for interaction tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from textual.app import App

import burrow
from burrow.broker.client import Broker, DemoBroker
from burrow.core.config import Settings
from burrow.ui.theme import ALL_THEMES, DEFAULT_DARK_THEME


class DialogTestApp(App[None]):
    """Lightweight host for standalone modal screens with Burrow's CSS and themes."""

    CSS_PATH = str(Path(burrow.__file__).with_name("app.tcss"))
    HORIZONTAL_BREAKPOINTS = [(0, "compact"), (100, "wide")]
    VERTICAL_BREAKPOINTS = [(0, "short"), (30, "tall")]

    def __init__(
        self,
        broker: Broker | DemoBroker | None = None,
        *,
        settings: Settings | None = None,
        theme: str = DEFAULT_DARK_THEME,
    ) -> None:
        super().__init__()
        self.broker = broker if broker is not None else DemoBroker()
        self.settings = settings if settings is not None else Settings(check_updates=False)
        self.notifications: list[tuple[str, dict[str, Any]]] = []
        for item in ALL_THEMES:
            self.register_theme(item)
        self.theme = theme
        self.animation_level = "none"

    def notify(
        self,
        message: str,
        *,
        title: str = "",
        severity: str = "information",
        timeout: float | None = None,
        markup: bool = True,
        **extra: Any,
    ) -> None:
        self.notifications.append(
            (
                message,
                {
                    "title": title,
                    "severity": severity,
                    "timeout": timeout,
                    "markup": markup,
                    **extra,
                },
            )
        )


@pytest.fixture
def dialog_app():
    return DialogTestApp
