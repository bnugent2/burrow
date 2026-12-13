"""Register Burrow with installed MCP clients, or print the manual configuration."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from burrow.core.config import config_path
from burrow.ui.cli_help import HelpParser

CLIENTS = {
    "claude": ("mcp", "add", "--transport", "stdio", "--scope", "user", "burrow", "--"),
    "codex": ("mcp", "add", "burrow", "--"),
}


def launcher() -> list[str]:
    entry = Path(sys.argv[0])
    if os.name == "nt" and not entry.suffix:
        entry = entry.with_suffix(".exe")
    if entry.stem.casefold() == "burrow" and entry.is_file():
        # Keep the installed launcher path, including a uv tool's symlink.
        return [str(entry.absolute())]
    return [sys.executable, "-m", "burrow"]


def display_command(argv: list[str]) -> str:
    if os.name == "nt":
        return "& " + " ".join("'" + part.replace("'", "''") + "'" for part in argv)
    return shlex.join(argv)


def setup_main(argv: list[str]) -> int:
    setup = argv[:1] == ["setup"]
    parser = HelpParser(
        prog="burrow agents setup" if setup else "burrow agents",
        usage="%(prog)s [OPTIONS]" if setup else "%(prog)s setup [OPTIONS]",
        description="Preview or register Burrow's local MCP server with installed clients.",
        examples=("burrow agents setup --print-only", "burrow agents setup --client codex"),
    )
    parser.add_argument("command", choices=("setup",), help=argparse.SUPPRESS)
    registration = parser.add_argument_group("Registration")
    registration.add_argument(
        "--client", choices=(*CLIENTS, "all"), default="all", help="client to set up (default: all)"
    )
    registration.add_argument("--print-only", action="store_true", help="preview without writing")
    settings_file = parser.add_argument_group("Settings")
    settings_file.add_argument(
        "--config", type=Path, metavar="PATH", help="use another settings file"
    )
    args = parser.parse_args(argv)
    settings = args.config.expanduser() if args.config else config_path()
    command = [*launcher(), "mcp", "--config", str(settings.absolute())]

    entry = {"command": command[0], "args": command[1:]}
    print("Manual stdio configuration (mcpServers JSON):")
    print(json.dumps({"mcpServers": {"burrow": {"type": "stdio", **entry}}}, indent=2))
    print("\nCodex config.toml:")
    print("[mcp_servers.burrow]")
    for key, value in entry.items():
        print(f"{key} = {json.dumps(value, ensure_ascii=False)}")

    failed = False
    for client, flags in CLIENTS.items():
        if args.client not in (client, "all"):
            continue
        binary = shutil.which(client)
        registration = [binary or client, *flags, *command]
        print(f"\n{client} {'(detected)' if binary else '(not on PATH)'}")
        print(display_command(registration), flush=True)
        if binary is None or args.print_only:
            continue
        try:
            answer = input(f"Register the user-level 'burrow' entry in {client}? [y/N] ")
        except EOFError:
            break
        except KeyboardInterrupt:
            print()
            return 130
        if answer.strip().lower() not in {"y", "yes"}:
            continue
        try:
            result = subprocess.run(registration, check=False, timeout=30)  # noqa: S603 - selected local CLI
            failed |= result.returncode != 0
        except OSError, subprocess.TimeoutExpired:
            print(f"Could not register Burrow with {client}.", file=sys.stderr)
            failed = True
    return int(failed)


def mcp_main(argv: list[str]) -> int:
    parser = HelpParser(
        prog="burrow mcp",
        usage="%(prog)s [OPTIONS]",
        description="Run Burrow's local Model Context Protocol server over stdio.",
        examples=("burrow mcp", "burrow mcp --demo"),
    )
    workspace = parser.add_argument_group("Workspace")
    workspace.add_argument("--config", type=Path, metavar="PATH", help="use another settings file")
    workspace.add_argument("--demo", action="store_true", help="serve an offline simulated broker")
    args = parser.parse_args(argv)
    from burrow.agent.server import create_server
    from burrow.core.config import Settings

    path = args.config.expanduser().absolute() if args.config else config_path()
    try:
        if not args.demo:
            Settings.load(path)
    except OSError, ValueError:
        parser.error("Could not load Burrow settings.")
    create_server(path, demo=args.demo).run(transport="stdio")
    return 0
