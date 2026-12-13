"""Command-line entry point for headless expectations."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from contextlib import AsyncExitStack
from dataclasses import asdict
from pathlib import Path

from burrow.broker.client import BrokerError, DemoBroker
from burrow.broker.kube import Tunnel
from burrow.core.config import Settings, config_path
from burrow.core.expect import (
    DEFAULT_COUNT,
    DEFAULT_TIMEOUT,
    Assertion,
    AssertionResult,
    run_assertion,
)
from burrow.ui.cli_help import HelpParser
from burrow.watches.core import Condition

MESSAGES = {
    "matched": "Expected messages received.",
    "timeout": "The listening timeout expired.",
    "delivery_limit": "The delivery scan limit was reached.",
    "source_ended": "The source ended before the assertion was satisfied.",
    "startup_timeout": "The consumer did not become ready in time.",
    "broker_unavailable": "Could not connect or keep reading. Check the profile, broker and permissions.",
    "settings_unavailable": "Could not load the Burrow settings.",
}


async def run(args: argparse.Namespace, request: Assertion, settings: Settings) -> AssertionResult:
    async def ready() -> None:
        if args.ready:
            print("READY", file=sys.stderr, flush=True)

    async with AsyncExitStack() as stack:
        if args.demo:
            if args.profile is not None:
                raise ValueError("Choose either demo mode or a saved profile.")
            broker = DemoBroker()
        else:
            name = args.profile if args.profile is not None else settings.profile
            profile = settings.profiles.get(name)
            if profile is None:
                raise ValueError("Choose a saved profile with --profile or set a default profile.")
            direct = profile.broker()
            use_tunnel = bool(profile.context and profile.amqp_resource)
            if use_tunnel and "prod" not in direct.cluster_hint.casefold():
                direct.cluster_hint = profile.context
            if request.kind == "Exchange" and (direct.production_risk or direct.read_only):
                raise ValueError("Exchange taps require a writable, non-production profile.")
            broker = direct
            if use_tunnel:
                tunnel = Tunnel()
                stack.push_async_callback(tunnel.close)
                async with asyncio.timeout(30):
                    broker = await tunnel.connect(profile)
        return await run_assertion(broker, request, settings.mask_rules(), ready=ready)


def expect_main(argv: list[str]) -> int:
    parser = HelpParser(
        prog="burrow expect",
        usage="%(prog)s SOURCE --where CONDITION [OPTIONS]",
        description="Wait for matching RabbitMQ deliveries and return a script exit status.",
        examples=("burrow expect --demo --stream commerce.audit --where routing_key=order.paid",),
    )
    connection = parser.add_argument_group("Connection")
    connection.add_argument("--profile", metavar="NAME", help="use a saved connection profile")
    connection.add_argument("--config", type=Path, metavar="PATH", help="use another settings file")
    connection.add_argument("--demo", action="store_true", help="use simulated deliveries")
    sources = parser.add_argument_group("Source")
    source = sources.add_mutually_exclusive_group(required=True)
    source.add_argument("--stream", metavar="NAME", help="native RabbitMQ stream to read")
    source.add_argument(
        "--exchange", metavar="NAME", help="exchange to tap with an exclusive queue"
    )
    sources.add_argument(
        "--binding", metavar="KEY", help="exchange binding key (default: #, required for direct)"
    )
    sources.add_argument(
        "--confirm-tap",
        action="store_true",
        help="required to create the temporary exchange binding",
    )
    sources.add_argument(
        "--offset",
        choices=("first", "last", "next"),
        default="next",
        help="initial stream position (default: next)",
    )
    matching = parser.add_argument_group("Match and timeout")
    matching.add_argument(
        "--where",
        required=True,
        metavar="CONDITION",
        help="AND conditions, such as routing_key=order.* json.status=ready",
    )
    matching.add_argument(
        "--count", type=int, default=DEFAULT_COUNT, help=f"match count (default: {DEFAULT_COUNT})"
    )
    matching.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        metavar="SECONDS",
        help=f"listening time (default: {DEFAULT_TIMEOUT} seconds)",
    )
    output = parser.add_argument_group("Script output")
    output.add_argument(
        "--ready",
        action="store_true",
        help="write READY to stderr after the consumer is registered",
    )
    output.add_argument("--json", action="store_true", help="write a JSON result to stdout")
    args = parser.parse_args(argv)

    detail = None
    try:
        settings = (
            Settings()
            if args.demo
            else Settings.load(args.config.expanduser() if args.config else config_path())
        )
    except OSError, ValueError:
        result = AssertionResult("error", "settings_unavailable")
    else:
        try:
            request = Assertion(
                "Stream" if args.stream is not None else "Exchange",
                args.stream if args.stream is not None else args.exchange,
                Condition.parse(args.where),
                args.count,
                args.timeout,
                args.binding,
                args.offset,
                args.confirm_tap,
            )
            request.validate()
            result = asyncio.run(run(args, request, settings))
        except ValueError as exc:
            result = AssertionResult("error", "invalid_request")
            detail = str(exc)
        except BrokerError, OSError, TimeoutError:
            result = AssertionResult("error", "broker_unavailable")
        except KeyboardInterrupt:
            return 130
    if args.json:
        # Outcomes contain counts and stable reason codes, never message data.
        print(json.dumps(asdict(result)))
        if detail is not None:
            print(detail, file=sys.stderr)
    else:
        print(
            f"{result.outcome.upper()} · {detail or MESSAGES[result.reason]} ({result.matched} matched, {result.received} received)"
        )
    return result.exit_code
