"""Bounded system appearance detection for interactive terminals."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import sys

from burrow.ui.theme import DEFAULT_DARK_THEME, DEFAULT_LIGHT_THEME

PROBE_TIMEOUT = 0.22


def terminal_appearance(value: str) -> bool | None:
    """Return True for light when COLORFGBG provides an unambiguous palette index."""
    fields = value.split(";")
    if len(fields) < 2 or not fields[-1].isascii() or not fields[-1].isdecimal():
        return None
    if len(fields[-1]) > 3:
        return None
    color = int(fields[-1])
    if color < 16:
        # Most ANSI palettes use indices 0–6 and 8 as darker colors.
        return color == 7 or color >= 9
    if color < 232:
        red, other = divmod(color - 16, 36)
        green, blue = divmod(other, 6)
        levels = (0, 95, 135, 175, 215, 255)
        return (0.213 * levels[red] + 0.715 * levels[green] + 0.072 * levels[blue]) >= 155
    if color < 256:
        return 8 + (color - 232) * 10 >= 155
    return None


async def probe(*args: str) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError, NotImplementedError:
        return ""
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), PROBE_TIMEOUT)
    except TimeoutError, asyncio.CancelledError:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        await proc.wait()
        raise
    return stdout.decode(errors="replace").strip() if proc.returncode == 0 else ""


async def desktop_appearance() -> bool | None:
    async def read(*args: str) -> str:
        try:
            return await probe(*args)
        except TimeoutError:
            return ""

    if sys.platform == "win32":
        output = await read(
            "reg.exe",
            "query",
            r"HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            "/v",
            "AppsUseLightTheme",
        )
        match = re.search(r"AppsUseLightTheme\s+REG_DWORD\s+0x([01])\b", output, re.I)
        return match.group(1) == "1" if match else None
    if sys.platform == "darwin":
        output = await read("defaults", "read", "-g", "AppleInterfaceStyle")
        # macOS normally leaves this key unset in light mode. Check that defaults
        # can read the domain before treating an unset key as a light preference.
        if output:
            return output.casefold() != "dark"
        return True if await read("defaults", "read", "-g", "AppleLanguages") else None
    if sys.platform.startswith("linux"):
        if os.getenv("DBUS_SESSION_BUS_ADDRESS"):
            output = await read(
                "gdbus",
                "call",
                "--session",
                "--dest",
                "org.freedesktop.portal.Desktop",
                "--object-path",
                "/org/freedesktop/portal/desktop",
                "--method",
                "org.freedesktop.portal.Settings.Read",
                "org.freedesktop.appearance",
                "color-scheme",
            )
            match = re.search(r"uint32\s+([12])\b", output)
            if match:
                return match.group(1) == "2"
        if os.getenv("XDG_CURRENT_DESKTOP") or os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"):
            output = (
                (await read("gsettings", "get", "org.gnome.desktop.interface", "color-scheme"))
                .strip("'\"")
                .casefold()
            )
            if output in {"prefer-dark", "prefer-light"}:
                return output == "prefer-light"
    return None


def interactive_terminal() -> bool:
    return all(getattr(stream, "isatty", lambda: False)() for stream in (sys.stdin, sys.stdout))


async def detect_theme(*, tty: bool | None = None) -> str:
    if not (interactive_terminal() if tty is None else tty):
        return DEFAULT_DARK_THEME
    light = terminal_appearance(os.getenv("COLORFGBG", ""))
    if light is None and not (os.getenv("SSH_CONNECTION") or os.getenv("SSH_TTY")):
        with contextlib.suppress(asyncio.TimeoutError):
            light = await asyncio.wait_for(desktop_appearance(), 0.55)
    return DEFAULT_LIGHT_THEME if light else DEFAULT_DARK_THEME
