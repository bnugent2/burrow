"""Optional system dialogs. The terminal picker is always available."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from contextlib import suppress
from pathlib import Path

from burrow.core.file_paths import PathRequest

WINDOWS_DIALOG = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Windows.Forms
$o = ConvertFrom-Json $env:BURROW_PICKER_OPTIONS
if ($o.mode -eq 'folder') {
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = $o.title
    $dialog.SelectedPath = $o.directory
    $dialog.ShowNewFolderButton = $o.new_folder
    try {
        if ($dialog.ShowDialog() -eq 'OK') { [Console]::Write($dialog.SelectedPath) }
    } finally { $dialog.Dispose() }
} else {
    if ($o.mode -eq 'save') {
        $dialog = New-Object System.Windows.Forms.SaveFileDialog
        $dialog.OverwritePrompt = $false
    } else {
        $dialog = New-Object System.Windows.Forms.OpenFileDialog
    }
    $dialog.Title = $o.title
    $dialog.InitialDirectory = $o.directory
    $dialog.FileName = $o.name
    if ($o.filter) { $dialog.Filter = 'Supported files|' + $o.filter }
    try {
        if ($dialog.ShowDialog() -eq 'OK') { [Console]::Write($dialog.FileName) }
    } finally { $dialog.Dispose() }
}
"""
MAC_DIALOG = """
on run argv
    set pickerMode to item 1 of argv
    set heading to item 2 of argv
    set startFolder to (POSIX file (item 3 of argv)) as alias
    try
        if pickerMode is "folder" then
            set picked to choose folder with prompt heading default location startFolder
        else if pickerMode is "save" then
            set picked to choose file name with prompt heading default location startFolder default name (item 4 of argv)
        else
            set picked to choose file with prompt heading default location startFolder
        end if
        return POSIX path of picked
    on error number -128
        return ""
    end try
end run
"""


def available_picker() -> str | None:
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return None
    if sys.platform == "win32":
        return shutil.which("powershell.exe")
    if sys.platform == "darwin":
        return shutil.which("osascript")
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        names = (
            ("kdialog", "zenity")
            if "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
            else ("zenity", "kdialog")
        )
        return next((path for command in names if (path := shutil.which(command))), None)
    return None


def dialog_args(
    command: str, request: PathRequest, directory: Path, name: str
) -> tuple[list[str], dict]:
    program = Path(command).name.casefold()
    pattern = " ".join(f"*{suffix}" for suffix in request.suffixes)
    env = dict(os.environ)
    if program == "powershell.exe":
        env["BURROW_PICKER_OPTIONS"] = json.dumps(
            dict(
                title=request.title,
                mode=request.mode,
                directory=str(directory),
                name=name,
                filter=pattern.replace(" ", ";"),
                new_folder=request.new_folder,
            )
        )
        return [command, "-NoProfile", "-NonInteractive", "-STA", "-Command", WINDOWS_DIALOG], env
    if program == "osascript":
        return [command, "-e", MAC_DIALOG, request.mode, request.title, str(directory), name], env
    initial = str(directory / name) if name and request.mode == "save" else str(directory) + os.sep
    if program == "kdialog":
        option = {
            "open": "--getopenfilename",
            "save": "--getsavefilename",
            "folder": "--getexistingdirectory",
        }[request.mode]
        args = [command, "--title", request.title, option, initial]
        if pattern and request.mode != "folder":
            args.append(pattern)
        return args, env
    args = [command, "--file-selection", f"--title={request.title}", f"--filename={initial}"]
    if request.mode == "folder":
        args.append("--directory")
    elif request.mode == "save":
        args.append("--save")
    if pattern and request.mode != "folder":
        args.append(f"--file-filter=Supported files | {pattern}")
    return args, env


async def choose_system(
    command: str, request: PathRequest, directory: Path, name: str
) -> str | None:
    args, env = dialog_args(command, request, directory, name)
    process = await asyncio.create_subprocess_exec(  # noqa: S603 - fixed helpers, no shell
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        stdin=asyncio.subprocess.DEVNULL,
        env=env,
    )
    try:
        output, _ = await process.communicate()
    except asyncio.CancelledError:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 2)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        raise
    if process.returncode == 1 and Path(command).name in {"zenity", "kdialog"}:
        return None
    if process.returncode != 0:
        raise ValueError("Could not open the system dialog. Use Browse in Burrow.")
    return output.decode().removesuffix("\n").removesuffix("\r") or None
