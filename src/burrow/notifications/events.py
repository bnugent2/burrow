from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Literal

Severity = Literal["information", "warning", "error"]


class NotificationEvent(StrEnum):
    DONE = "done"
    FAILED = "error"
    ATTENTION = "attention"
    INFO = "info"

    @property
    def label(self) -> str:
        return {
            self.DONE: "Task finished",
            self.FAILED: "Task failed",
            self.ATTENTION: "Attention needed",
            self.INFO: "Information",
        }[self]

    @property
    def severity(self) -> Severity:
        if self is self.FAILED:
            return "error"
        if self is self.ATTENTION:
            return "warning"
        return "information"


@dataclass(frozen=True)
class Notification:
    event: NotificationEvent
    title: str
    message: str
    duration: float | None = None
    detail: str | None = None
    prompt_visible: bool = False
    severity: Severity | None = None
    timeout: float | None = None
    markup: bool = False

    def external(self, show_details: bool) -> Notification:
        if show_details:
            return replace(self, markup=False)
        return Notification(self.event, "Burrow", self.event.label)
