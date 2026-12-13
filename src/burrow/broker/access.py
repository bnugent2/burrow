from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from contextlib import suppress
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from burrow.broker.client import BrokerError
from burrow.broker.kube import Tunnel, secret_credentials
from burrow.core.config import Profile, Settings, config_path
from burrow.core.models import terminal_text
from burrow.ui.cli_help import HelpParser
from burrow.ui.diagnostics import exit_notice, print_exit_notice


async def credentials_for(profile: Profile) -> tuple[str, str]:
    if not profile.context or not profile.namespace or not profile.secret:
        raise BrokerError("Set a context, namespace and named RabbitMQ Secret in the profile.")
    credentials = await secret_credentials(profile)
    if credentials is None:
        raise BrokerError("No RabbitMQ credentials were returned.")
    return credentials


def endpoints(profile: Profile, ports: dict[str, int]) -> dict[str, str]:
    urls = {}
    for kind, port in ports.items():
        original = urlsplit(getattr(profile, kind))
        if not original.hostname:
            raise BrokerError(f"The profile has no {kind} hostname.")
        urls[kind] = urlunsplit(original._replace(netloc=f"127.0.0.1:{port}"))
        if original.scheme in {"amqps", "https"}:
            urls[f"{kind}_tls_name"] = original.hostname
    return urls


async def run_access(args: argparse.Namespace, profile: Profile) -> int:
    if args.command == "credentials":
        if args.show:
            user, password = await credentials_for(profile)
            print(json.dumps({"username": user, "password": password}, ensure_ascii=True))
        else:
            print("Use --show to write the configured Secret credentials to stdout.")
        return 0

    argv = args.execute
    if argv == []:
        raise BrokerError("Provide a command after --exec.")
    credentials = (
        await credentials_for(profile)
        if args.show_credentials or (argv is not None and profile.secret)
        else None
    )
    tunnel = Tunnel()
    try:
        urls = endpoints(
            profile,
            await tunnel.open_ports(
                profile,
                args.forward,
                amqp_local=args.amqp_local,
                management_local=args.management_local,
            ),
        )
        print(
            f"{terminal_text(profile.context)} / {terminal_text(profile.namespace)}",
            file=sys.stderr,
        )
        for key, value in urls.items():
            print(f"{key} {terminal_text(value)}", file=sys.stderr, flush=True)
        if args.show_credentials and credentials is not None:
            user, password = credentials
            print(
                json.dumps({"username": user, "password": password}, ensure_ascii=True), flush=True
            )
        if argv is None:
            await tunnel.wait()
            raise BrokerError(
                "A port forward stopped. Check whether the target pod restarted or the connection dropped."
            )
        env = dict(os.environ)
        for kind in ("AMQP", "MANAGEMENT"):
            env.pop(f"RABBITMQ_{kind}_URL", None)
            env.pop(f"RABBITMQ_{kind}_TLS_NAME", None)
        for key, value in urls.items():
            suffix = key.upper() if key.endswith("_name") else f"{key.upper()}_URL"
            env[f"RABBITMQ_{suffix}"] = value
        if credentials is not None:
            user, password = credentials
            if "amqp" in urls:
                url = urlsplit(urls["amqp"])
                auth = f"{quote(user, safe='')}:{quote(password, safe='')}"
                env["RABBITMQ_AMQP_URL"] = urlunsplit(url._replace(netloc=f"{auth}@{url.netloc}"))
            env.update(RABBITMQ_USER=user, RABBITMQ_PASSWORD=password)
        child = await asyncio.create_subprocess_exec(*argv, env=env)
        process = asyncio.create_task(child.wait())
        watcher = asyncio.create_task(tunnel.wait())
        try:
            done, _ = await asyncio.wait({process, watcher}, return_when=asyncio.FIRST_COMPLETED)
            if process in done:
                status = process.result()
                return status if status >= 0 else 128 - status
            raise BrokerError("A port forward stopped while the child command was running.")
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    child.terminate()
                try:
                    await asyncio.wait_for(asyncio.shield(process), 3)
                except TimeoutError:
                    with suppress(ProcessLookupError):
                        child.kill()
                    await process
    finally:
        await tunnel.close()


def access_main(command: str, argv: list[str]) -> int:
    tunnel = command == "tunnel"
    parser = HelpParser(
        prog=f"burrow {command}",
        usage="%(prog)s --profile NAME [OPTIONS]",
        description=(
            "Forward RabbitMQ ports from Kubernetes, with or without a local child command."
            if tunnel
            else "Read RabbitMQ credentials from the Secret named in a Kubernetes profile."
        ),
        examples=(
            ("burrow tunnel --profile dev --forward both",)
            if tunnel
            else ("burrow credentials --profile dev --show",)
        ),
    )
    parser.set_defaults(command=command)
    profile = parser.add_argument_group("Kubernetes profile")
    profile.add_argument("--profile", required=True, metavar="NAME", help="saved profile to use")
    profile.add_argument("--config", type=Path, metavar="PATH", help="use another settings file")
    if tunnel:
        forwarding = parser.add_argument_group("Port forwarding")
        forwarding.add_argument(
            "--forward",
            choices=("amqp", "management", "both"),
            default="both",
            metavar="KIND",
            help="ports to forward: amqp, management, or both (default)",
        )
        forwarding.add_argument(
            "--amqp-local",
            type=int,
            default=0,
            metavar="PORT",
            help="local AMQP port (default: choose a free port)",
        )
        forwarding.add_argument(
            "--management-local",
            type=int,
            default=0,
            metavar="PORT",
            help="local management port (default: choose a free port)",
        )
        child = parser.add_argument_group("Child command")
        child.add_argument(
            "--exec",
            dest="execute",
            nargs=argparse.REMAINDER,
            metavar="COMMAND",
            help="run a local command with connection details in its environment",
        )
    output = parser.add_argument_group("Credentials")
    output.add_argument(
        "--show-credentials" if tunnel else "--show",
        action="store_true",
        help="explicitly write credentials to stdout",
    )
    # argparse REMAINDER does not accept a bare -- as its first value.
    if command == "tunnel" and "--exec" in argv:
        index = argv.index("--exec") + 1
        if argv[index : index + 1] == ["--"]:
            argv = [*argv[:index], *argv[index + 1 :]]
    args = parser.parse_args(argv)
    try:
        config = Settings.load(args.config.expanduser() if args.config else config_path())
        profile = config.profiles.get(args.profile)
        if profile is None:
            raise BrokerError("Unknown saved Kubernetes connection profile.")
        return asyncio.run(run_access(args, profile))
    except KeyboardInterrupt:
        return 130
    except (BrokerError, OSError, ValueError) as exc:
        message = (
            str(exc)
            if isinstance(exc, (BrokerError, ValueError))
            else "Could not open the settings or run the local command."
        )
        print_exit_notice(exit_notice("Burrow access error", terminal_text(message)))
        return 3
