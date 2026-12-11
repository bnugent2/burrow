from __future__ import annotations

import argparse
import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path

from .broker import BrokerError
from .config import Settings, config_path
from .diagnostics import exit_notice, print_exit_notice
from .local_broker import (
    DEFAULT_IMAGE,
    DEFAULT_NAME,
    LocalBrokerSpec,
    lifecycle,
    prepare_broker,
    wait_ready,
)
from .models import terminal_text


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
    parser = argparse.ArgumentParser(
        prog="burrow local", description="Manage a local Docker RabbitMQ broker."
    )
    parser.add_argument("--config", type=Path, help="alternate Burrow settings file")
    actions = parser.add_subparsers(dest="action", required=True)
    for action, description in (
        ("create", "create and start a persistent broker"),
        ("status", "show the broker's Docker state and endpoints"),
        ("start", "start a stopped broker"),
        ("stop", "stop the broker and keep its data"),
        ("restart", "restart the broker"),
        ("credentials", "show the saved broker credentials on request"),
    ):
        command = actions.add_parser(action, help=description)
        command.add_argument(
            "--name", default=DEFAULT_NAME, help=f"container name (default: {DEFAULT_NAME})"
        )
        if action == "credentials":
            command.add_argument("--show", action="store_true", help="write credentials to stdout")
        if action == "create":
            defaults = LocalBrokerSpec()
            command.add_argument("--image", default=DEFAULT_IMAGE)
            command.add_argument("--amqp-port", type=int, default=defaults.amqp)
            command.add_argument("--management-port", type=int, default=defaults.management)
            command.add_argument("--stream-port", type=int, default=defaults.stream)
            command.add_argument("--user", default=defaults.user)
            command.add_argument(
                "--password-env",
                metavar="NAME",
                help="read a password from this variable; otherwise generate one",
            )
            command.add_argument("--vhost", default=defaults.vhost)
            command.add_argument(
                "--make-default", action="store_true", help="make this the launch profile"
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
