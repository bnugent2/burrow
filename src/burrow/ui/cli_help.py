"""Readable argparse help that also works in a pipe or a narrow terminal."""

from __future__ import annotations

import argparse
import sys
from textwrap import fill, wrap
from typing import TYPE_CHECKING, TextIO, cast

from rich.console import Console
from rich.text import Text

if TYPE_CHECKING:
    from _typeshed import SupportsWrite


def help_intro(description: str, examples: tuple[str, ...]) -> str:
    if not examples:
        return description
    commands = "\n".join(f"  {example}" for example in examples)
    return f"{description}\n\nExamples\n{commands}"


class HelpFormatter(argparse.HelpFormatter):
    def __init__(self, prog: str, **kwargs):
        super().__init__(prog, **kwargs)
        if self._width < 58:
            self._max_help_position = 4

    def _format_usage(self, usage, actions, groups, prefix):
        rendered = super()._format_usage(usage, actions, groups, prefix)
        return "\n".join(
            fill(line, self._width, subsequent_indent="  ", break_on_hyphens=False)
            if len(line) > self._width
            else line
            for line in rendered.split("\n")
        )

    def _fill_text(self, text: str, width: int, indent: str) -> str:
        lines = []
        for line in text.splitlines():
            content = line.lstrip()
            padding = indent + line[: len(line) - len(content)]
            lines.append(
                fill(
                    content,
                    width,
                    initial_indent=padding,
                    subsequent_indent=padding + ("  " if line.startswith("  ") else ""),
                    break_on_hyphens=False,
                )
                if content
                else ""
            )
        return "\n".join(lines)

    def _split_lines(self, text: str, width: int) -> list[str]:
        return wrap(" ".join(text.split()), width, break_on_hyphens=False)


class HelpParser(argparse.ArgumentParser):
    def __init__(self, *, description: str = "", examples: tuple[str, ...] = (), **kwargs):
        kwargs.setdefault("color", False)
        super().__init__(
            description=help_intro(description, examples),
            formatter_class=HelpFormatter,
            **kwargs,
        )
        self._optionals.title = "Help"

    def print_help(self, file: SupportsWrite[str] | None = None) -> None:
        self.write_help(self.format_help(), file if file is not None else sys.stdout)

    @staticmethod
    def write_help(content: str, stream: SupportsWrite[str]) -> None:
        if not getattr(stream, "isatty", lambda: False)():
            stream.write(content)
            return
        console = Console(file=cast(TextIO, stream), highlight=False)
        if console.no_color or console.color_system is None:
            stream.write(content)
            return
        text = Text()
        for line in content.splitlines(keepends=True):
            heading = line.rstrip()
            if heading == "Examples" or (heading.endswith(":") and heading == heading.lstrip()):
                text.append(heading, style="bold yellow")
                text.append(line[len(heading) :])
            elif line.startswith("usage:"):
                text.append("usage:", style="bold yellow")
                text.append(line[len("usage:") :])
            else:
                text.append(line)
        console.print(text, end="", soft_wrap=True)
