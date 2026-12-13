from __future__ import annotations

from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from textual.worker import WorkerFailed

from burrow.core.models import terminal_text


def exit_notice(title: str, message: str, hint: str = "", *, style: str = "red") -> Panel:
    body = Text(message)
    if hint:
        body.append(f"\n\n{hint}", style="dim")
    return Panel(
        body, title=Text(title, style=f"bold {style}"), title_align="left", border_style=style
    )


def crash_notice(error: Exception) -> Panel:
    cause = error.error if isinstance(error, WorkerFailed) else error
    frames = []
    traceback = cause.__traceback__
    while traceback is not None:
        code = traceback.tb_frame.f_code
        frames.append(f"{Path(code.co_filename).name}:{traceback.tb_lineno} in {code.co_name}")
        traceback = traceback.tb_next
    frames = [terminal_text(frame) for frame in frames[-3:]]
    message = "\n".join((terminal_text(type(cause).__name__), *frames))
    return exit_notice(
        "Burrow closed unexpectedly",
        message,
        "Try burrow --demo to test startup without a broker. Include these details when reporting the issue.",
    )


def print_exit_notice(notice: Panel) -> None:
    console = Console(stderr=True)
    if console.is_terminal:
        console.print(notice)
    else:
        console.print(notice.title, highlight=False)
        console.print(notice.renderable, highlight=False, soft_wrap=True)
