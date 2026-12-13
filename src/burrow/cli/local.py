from __future__ import annotations

import argparse
import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path

from burrow.broker.client import BrokerError
from burrow.broker.local_broker import (
    DEFAULT_IMAGE,
    DEFAULT_NAME,
    LocalBrokerSpec,
    lifecycle,
    prepare_broker,
    wait_ready,
)
from burrow.core.config import Settings, config_path
from burrow.core.models import terminal_text
from burrow.ui.cli_help import HelpParser
from burrow.ui.diagnostics import exit_notice, print_exit_notice


async def run_local(args: argparse.Namespace, path: Path) -> None:
    config = Settings.load(path)
    profile = config.profiles.get(args.name)
    if args.action == "credentials":
        if not args.show:
            print("Pass --show to write the saved broker credentials to stdout.")
            return
        if profile is None or profile.docker_container != args.name:
            raise BrokerError("No saved Docker broker credentials match that name.")
        print(
            json.dumps({"username": profile.user, "password": profile.password}, ensure_ascii=True)
        )
        return
    if args.action == "create":
        if profile is not None:
            raise BrokerError("A saved profile already uses that name. Choose another name.")
        password = ""
        if args.password_env:
            password = os.environ.get(args.password_env, "")
            if not password:
                raise BrokerError("The password environment variable is empty or missing.")
        spec = LocalBrokerSpec(
            args.name,
            args.image,
            args.amqp_port,
            args.management_port,
            args.stream_port,
            args.user,
            password,
            args.vhost,
        )
        async with prepare_broker(spec, print) as profile:
            replace(
                config,
                profiles={**config.profiles, profile.name: profile},
                profile=profile.name if args.make_default else config.profile,
                setup_complete=True,
            ).save(path)
        print(f"Saved profile {profile.name}. Starting RabbitMQ…")
        status = await lifecycle(spec.name, "start")
    else:
        status = await lifecycle(args.name, args.action)
    if (
        args.action in {"create", "start", "restart"}
        and profile is not None
        and profile.docker_container == args.name
    ):
        await wait_ready(profile)
    stream = f" · Stream 127.0.0.1:{status.stream_port}" if status.stream_port else ""
    print(f"{terminal_text(args.name)} · {terminal_text(status.state)}{stream}")
    if profile is not None and profile.docker_container == args.name:
        print(f"AMQP {terminal_text(profile.amqp)}\nManagement {terminal_text(profile.management)}")
        if args.action == "create":
            print(f"Open Burrow with: burrow --profile {profile.name}")


def local_main(argv: list[str]) -> int:
    parser = HelpParser(
        prog="burrow local",
        usage="%(prog)s [--config PATH] COMMAND [OPTIONS]",
        description="Create or manage a persistent RabbitMQ broker in Docker.",
        examples=("burrow local create --name dev-rabbit", "burrow local status --name dev-rabbit"),
    )
    settings = parser.add_argument_group("Settings")
    settings.add_argument("--config", type=Path, metavar="PATH", help="use another settings file")
    actions = parser.add_subparsers(
        dest="action",
        required=True,
        metavar="COMMAND",
        title="Commands",
        description="Run burrow local COMMAND --help for command options.",
    )
    for action, description in (
        ("create", "create and start a persistent broker"),
        ("status", "show the broker's Docker state and endpoints"),
        ("start", "start a stopped broker"),
        ("stop", "stop the broker and keep its data"),
        ("restart", "restart the broker"),
        ("credentials", "show the saved broker credentials on request"),
    ):
        example = f"burrow local {action} --name dev-rabbit"
        command = actions.add_parser(
            action,
            help=description,
            usage="%(prog)s [OPTIONS]",
            description=f"{description.capitalize()}.",
            examples=(f"{example} --show" if action == "credentials" else example,),
            epilog="For another settings file, use burrow local --config PATH COMMAND.",
        )
        broker = command.add_argument_group("Broker")
        broker.add_argument(
            "--name",
            default=DEFAULT_NAME,
            metavar="NAME",
            help=f"container name (default: {DEFAULT_NAME})",
        )
        if action == "credentials":
            broker.add_argument("--show", action="store_true", help="write credentials to stdout")
        if action == "create":
            defaults = LocalBrokerSpec()
            broker.add_argument(
                "--image", default=DEFAULT_IMAGE, help=f"Docker image (default: {DEFAULT_IMAGE})"
            )
            broker.add_argument(
                "--vhost", default=defaults.vhost, help=f"virtual host (default: {defaults.vhost})"
            )
            ports = command.add_argument_group("Loopback ports")
            ports.add_argument(
                "--amqp-port",
                type=int,
                default=defaults.amqp,
                metavar="PORT",
                help=f"AMQP port (default: {defaults.amqp})",
            )
            ports.add_argument(
                "--management-port",
                type=int,
                default=defaults.management,
                metavar="PORT",
                help=f"management port (default: {defaults.management})",
            )
            ports.add_argument(
                "--stream-port",
                type=int,
                default=defaults.stream,
                metavar="PORT",
                help=f"native stream port (default: {defaults.stream})",
            )
            credentials = command.add_argument_group("Credentials")
            credentials.add_argument(
                "--user", default=defaults.user, help=f"broker username (default: {defaults.user})"
            )
            credentials.add_argument(
                "--password-env",
                metavar="NAME",
                help="read a password from this variable; otherwise generate one",
            )
            profile = command.add_argument_group("Saved profile")
            profile.add_argument(
                "--make-default",
                action="store_true",
                help="make the new profile the launch default",
            )
    args = parser.parse_args(argv)
    try:
        asyncio.run(run_local(args, args.config.expanduser() if args.config else config_path()))
    except KeyboardInterrupt:
        return 130
    except (BrokerError, OSError, ValueError) as exc:
        message = (
            str(exc)
            if not isinstance(exc, OSError)
            else "Could not read or save the local broker profile."
        )
        print_exit_notice(exit_notice("Local RabbitMQ", terminal_text(message)))
        return 3
    return 0
