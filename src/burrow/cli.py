from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import IO
from urllib.parse import quote

from rich.console import Console

from .access import access_main
from .app import BurrowApp
from .broker import Broker, BrokerError, DemoBroker
from .config import Profile, Settings, config_path
from .diagnostics import crash_notice, exit_notice, print_exit_notice
from .exports import QUEUE_WARNING, ExportControl, Plan, run_exports
from .history import History
from .home import BRAND_LOCKUP, TUNNEL_ICON, WORDMARK, brand_art
from .kube import Tunnel
from .live_topology.simulator import SCENARIOS
from .local_cli import local_main
from .models import terminal_text
from .notifications import NotificationEvent
from .notifications.runtime import test_notification
from .theme import EMBER, THEME_CHOICES
from .updates import (
    UpdateError,
    check_for_update,
    configured_index,
    installed_version,
    validate_index,
)


def print_brand(stream: IO[str], caption: str = "") -> bool:
    if not stream.isatty():
        return False
    console = Console(file=stream)
    stencil = next(
        (art for art in (BRAND_LOCKUP, WORDMARK, TUNNEL_ICON) if len(art[0]) <= console.width),
        None,
    )
    if stencil is None:
        return False
    mark = brand_art(stencil, EMBER, monochrome=console.no_color or console.color_system is None)
    try:
        mark.plain.encode(getattr(stream, "encoding", None) or "utf-8")
    except UnicodeEncodeError:
        return False
    console.print(mark)
    if caption:
        print(caption, file=stream)
    return True


class BurrowParser(argparse.ArgumentParser):
    def print_help(self, file=None) -> None:
        if (file is None or file is sys.stdout) and print_brand(sys.stdout):
            print()
        super().print_help(file)


class VersionAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None) -> None:
        version = installed_version()
        if not print_brand(sys.stdout, f"v{version}"):
            print(f"Burrow {version}")
        parser.exit()


def environment_broker() -> Broker:
    user = os.getenv("RABBITMQ_USER", "guest")
    password = os.getenv("RABBITMQ_PASSWORD", "guest")
    amqp = os.getenv(
        "RABBITMQ_AMQP_URL", f"amqp://{quote(user, safe='')}:{quote(password, safe='')}@localhost/"
    )
    management = os.getenv("RABBITMQ_MANAGEMENT_URL", "http://localhost:15672")
    return Broker(management, amqp, user, password)


async def run(
    args: argparse.Namespace,
    config: Settings,
    path: Path,
    profile: Profile | None,
    plan: Plan | None,
) -> int:
    tunnel = Tunnel() if args.kubernetes else None
    try:
        if tunnel is not None and profile is not None:
            broker = await tunnel.connect(profile)
        elif args.demo:
            broker = DemoBroker()
        else:
            broker = profile.broker() if profile is not None else environment_broker()
        if plan is not None:
            if args.inspect:
                sources = {(source.kind, source.name): source for source in await broker.topology()}
                missing = False
                for target in plan.targets:
                    source = sources.get((target.kind, target.name))
                    missing |= source is None
                    status = (
                        "missing"
                        if source is None
                        else (
                            f"{source.ready if source.ready is not None else '—'} ready  ·  "
                            f"{source.consumers if source.consumers is not None else '—'} consumers"
                        )
                    )
                    print(f"{target.kind}  {terminal_text(target.name)}  ·  {status}")
                return int(missing)
            control = ExportControl.create()
            directory, results = await run_exports(broker, plan, control)
            for result in results:
                oversized = (
                    f"  ·  {result.oversized_parts:,} oversized parts"
                    if result.oversized_parts
                    else ""
                )
                print(
                    f"{terminal_text(result.target.name)}  ·  {result.state}  ·  {result.count} saved  ·  {result.reason}{oversized}"
                )
            print(f"Output {terminal_text(str(directory))}")
            if control.cancel.is_set() or any(result.state == "Cancelled" for result in results):
                return 130
            return int(any(result.state != "Complete" for result in results))
        database = args.database or (
            Path(config.database).expanduser() if config.database else None
        )
        history = History(database.expanduser()) if database else None
        first_run = (
            not config.setup_complete
            and not config.profiles
            and profile is None
            and not args.demo
            and not any(os.getenv(key) for key in ("RABBITMQ_MANAGEMENT_URL", "RABBITMQ_AMQP_URL"))
        )
        app = BurrowApp(
            broker,
            history,
            theme=args.theme or config.theme,
            settings=config,
            settings_path=path,
            first_run=first_run,
            setup_on_launch=args.command == "configure",
            quiet=args.quiet,
            no_sound=args.no_sound,
            no_desktop=args.no_desktop_notify,
            topology_on_launch=args.command == "topology",
            topology_scenario=args.scenario or "fanout",
            topology_ascii=args.ascii,
            topology_no_motion=args.no_animation or os.getenv("BURROW_REDUCE_MOTION") == "1",
            topology_hud=args.debug_hud,
        )
        app.tunnel = tunnel
        try:
            await app.run_async()
        except Exception as exc:
            print_exit_notice(crash_notice(exc))
            return 1
        return app.return_code or 0
    finally:
        if tunnel is not None:
            await tunnel.close()


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "local":
        raise SystemExit(local_main(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] in {"tunnel", "credentials"}:
        raise SystemExit(access_main(sys.argv[1], sys.argv[2:]))
    parser = BurrowParser(
        prog="burrow",
        epilog=(
            "Use burrow local --help for Docker RabbitMQ, or burrow tunnel --help and "
            "burrow credentials --help for standalone Kubernetes access."
        ),
        description=(
            "Transmax internal developer tool for browsing RabbitMQ and inspecting "
            "live or recorded messages."
        ),
    )
    parser.add_argument(
        "--version", action=VersionAction, nargs=0, help="show the installed version"
    )
    maintenance = parser.add_mutually_exclusive_group()
    maintenance.add_argument(
        "--check-updates",
        action="store_true",
        help="check the package index without opening the TUI",
    )
    maintenance.add_argument(
        "--set-update-index", metavar="URL", help="save the package index for update checks"
    )
    maintenance.add_argument(
        "--icon-path", action="store_true", help="print the path to the installed app icon"
    )
    parser.add_argument("--scenario", choices=SCENARIOS, help="topology demo scenario")
    parser.add_argument("--no-animation", action="store_true", help="disable topology animation")
    parser.add_argument("--ascii", action="store_true", help="use ASCII glyphs in the topology map")
    parser.add_argument("--debug-hud", action="store_true", help="show topology frame statistics")
    parser.add_argument("--demo", action="store_true", help="open a simulated broker")
    parser.add_argument("--quiet", action="store_true", help="mute external notifications")
    parser.add_argument("--no-sound", action="store_true", help="disable notification sounds")
    parser.add_argument(
        "--no-desktop-notify", action="store_true", help="disable desktop notifications"
    )
    parser.add_argument(
        "--event",
        type=NotificationEvent,
        choices=tuple(NotificationEvent),
        help="notification event for notify-test",
    )
    parser.add_argument("--database", type=Path, help="capture database for this run")
    parser.add_argument("--theme", choices=THEME_CHOICES, help="theme for this run")
    parser.add_argument("--config", type=Path, help="alternate Burrow settings file")
    parser.add_argument("--profile", help="saved connection profile to use")
    parser.add_argument(
        "--kubernetes", action="store_true", help="start port forwarding using --profile"
    )
    parser.add_argument(
        "--plan", type=Path, help="execute a saved export plan without opening the TUI"
    )
    parser.add_argument(
        "--inspect", action="store_true", help="check target types and depths without exporting"
    )
    parser.add_argument(
        "--yes", action="store_true", help="confirm a headless export and its requeue effects"
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("configure", "notify-test", "topology"),
        help="open connection setup, test notifications, or open the live topology map",
    )
    args = parser.parse_args()
    if args.scenario and (args.command != "topology" or not args.demo):
        parser.error("--scenario requires topology --demo")
    if args.command == "topology" and (
        args.plan or args.check_updates or args.set_update_index is not None or args.icon_path
    ):
        parser.error("topology cannot be combined with headless commands")
    if args.event is not None and args.command != "notify-test":
        parser.error("--event requires notify-test")
    if args.command == "notify-test" and (
        args.plan
        or args.kubernetes
        or args.check_updates
        or args.set_update_index is not None
        or args.icon_path
        or args.profile
        or args.demo
        or args.database
        or args.inspect
    ):
        parser.error("notify-test cannot be combined with connection or maintenance options")
    if args.command == "configure" and (
        args.plan
        or args.kubernetes
        or args.check_updates
        or args.set_update_index is not None
        or args.icon_path
    ):
        parser.error("configure cannot be combined with headless commands or --kubernetes")
    if args.icon_path:
        filename = "icon.ico" if os.name == "nt" else "icon.png"
        print(Path(__file__).resolve().parent / "assets" / filename)
        return
    if args.inspect and not args.plan:
        parser.error("--inspect requires --plan")
    if args.demo and (args.profile or args.kubernetes):
        parser.error("--demo cannot be combined with profile or Kubernetes connections")
    if args.kubernetes and not args.profile:
        parser.error("--kubernetes requires --profile")
    path = args.config.expanduser() if args.config else config_path()
    try:
        config = Settings.load(path)
        if args.command == "notify-test":
            settings = config.notifications.effective(
                os.environ,
                quiet=args.quiet,
                no_sound=args.no_sound,
                no_desktop=args.no_desktop_notify,
            )
            asyncio.run(test_notification(args.event or NotificationEvent.DONE, settings))
            return
        if args.set_update_index is not None:
            config.update_index = validate_index(args.set_update_index.strip())
            if not config.update_index:
                parser.error("Enter an HTTPS package index ending in /simple.")
            config.save(path)
            print("Burrow update index saved.")
            return
        if args.check_updates:
            index = configured_index(config.update_index)
            if not index:
                parser.error("Set BURROW_UPDATE_INDEX or an update index in Settings.")
            latest = asyncio.run(check_for_update(index))
            print(
                f"Burrow {latest} is available. For a uv tool install, run uv tool upgrade burrow."
                if latest
                else f"Burrow {installed_version()} is up to date."
            )
            return
        name = "" if args.demo else args.profile or config.profile
        profile = config.profiles.get(name)
        if name and profile is None:
            parser.error("Unknown connection profile")
        plan = Plan.load(args.plan.expanduser()) if args.plan else None
        if plan and not args.inspect and not args.yes:
            parser.error(f"Pass --yes to execute this plan. {QUEUE_WARNING}")
        raise SystemExit(asyncio.run(run(args, config, path, profile, plan)))
    except KeyboardInterrupt:
        print_exit_notice(
            exit_notice("Burrow interrupted", "The operation was cancelled.", style="yellow")
        )
        raise SystemExit(130) from None
    except ValueError as exc:
        parser.error(terminal_text(str(exc)))
    except (BrokerError, UpdateError, OSError) as exc:
        message = (
            terminal_text(str(exc))
            if isinstance(exc, (BrokerError, UpdateError))
            else "Could not access the settings, input or output path."
        )
        print_exit_notice(exit_notice("Burrow could not continue", message))
        raise SystemExit(3) from None
    except Exception as exc:
        print_exit_notice(crash_notice(exc))
        raise SystemExit(1) from None
