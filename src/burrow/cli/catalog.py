"""Command-line shared catalog management and release reviews."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from burrow.catalog.shared import CatalogError
from burrow.catalog.transport import CatalogSource
from burrow.catalog.workspace import (
    SharedCatalogs,
    init_directory,
    review_text,
    validate_directory,
)
from burrow.core.config import config_path
from burrow.core.models import terminal_text
from burrow.ui.cli_help import HelpParser


def confirmed(args: argparse.Namespace, prompt: str) -> bool:
    if args.dry_run:
        return False
    if args.confirm:
        return True
    if not sys.stdin.isatty():
        raise CatalogError("Review the diff and pass --confirm to apply it.")
    try:
        return input(f"{prompt} [y/N] ").strip().casefold() in {"y", "yes"}
    except EOFError:
        return False


def add_confirmation_options(parser: argparse.ArgumentParser) -> argparse._ArgumentGroup:
    review = parser.add_argument_group("Review and confirmation")
    decisions = review.add_mutually_exclusive_group()
    decisions.add_argument("--confirm", action="store_true", help="apply the reviewed operation")
    decisions.add_argument("--dry-run", action="store_true", help="print the preview only")
    return review


def parser_for_catalogs() -> HelpParser:
    parser = HelpParser(
        prog="burrow catalog",
        usage="%(prog)s [--config PATH] COMMAND [OPTIONS]",
        description="Manage shared message catalogs and releases.",
        examples=("burrow catalog list", "burrow catalog sync team --dry-run"),
    )
    settings = parser.add_argument_group("Settings")
    settings.add_argument(
        "--config",
        type=Path,
        default=config_path(),
        metavar="PATH",
        help="use another settings file",
    )
    commands = parser.add_subparsers(
        dest="action",
        required=True,
        metavar="COMMAND",
        title="Commands",
        description="Run burrow catalog COMMAND --help for command options.",
    )

    def action(
        name: str, description: str, example: str = "", *, arguments: str = ""
    ) -> argparse.ArgumentParser:
        usage = f"%(prog)s {arguments} [OPTIONS]" if arguments else "%(prog)s [OPTIONS]"
        return commands.add_parser(
            name,
            help=description,
            usage=usage,
            description=f"{description.capitalize()}.",
            examples=(f"burrow catalog {name} {example}".rstrip(),),
            epilog="For another settings file, use burrow catalog --config PATH COMMAND.",
        )

    action("list", "show configured sources")
    add = action(
        "add",
        "configure a catalog source",
        "team git ssh://git@example.com/team/fixtures.git",
        arguments="ALIAS KIND URL",
    )
    add.add_argument("alias", help="local name for the source")
    add.add_argument(
        "kind",
        choices=("git", "https", "artifactory", "s3"),
        metavar="KIND",
        help="source type: git, https, artifactory, or s3",
    )
    add.add_argument("url", help="source URL without credentials")
    transport = add.add_argument_group("Source settings")
    transport.add_argument("--branch", default="main", help="Git release branch (default: main)")
    transport.add_argument(
        "--endpoint", default="", metavar="URL", help="S3-compatible HTTPS endpoint"
    )
    transport.add_argument(
        "--allow-direct", action="store_true", help="allow explicit direct Git releases"
    )
    transport.add_argument("--no-startup", action="store_true", help="skip this source at startup")
    remove = action("remove", "remove a source and its local cache", "team", arguments="ALIAS")
    remove.add_argument("alias", help="source to remove")
    startup = action(
        "startup", "change startup update checking for a source", "team off", arguments="ALIAS MODE"
    )
    startup.add_argument("alias", help="source to update")
    startup.add_argument(
        "setting", choices=("on", "off"), help="enable or disable startup checking"
    )
    check = action(
        "check", "check for an available update without applying it", "team", arguments="ALIAS"
    )
    check.add_argument("alias", help="source to check")
    sync = action("sync", "preview and apply a release", "team --dry-run", arguments="ALIAS")
    sync.add_argument("alias", help="source to sync")
    sync.add_argument_group("Release").add_argument(
        "--version", help="pin a version or use latest to resume following releases"
    )
    add_confirmation_options(sync)
    rollback = action(
        "rollback", "review and pin an earlier cached release", "team --dry-run", arguments="ALIAS"
    )
    rollback.add_argument("alias", help="source to roll back")
    rollback.add_argument_group("Release").add_argument(
        "--version", help="cached version (default: the previous release)"
    )
    add_confirmation_options(rollback)
    versions = action("versions", "list releases available offline", "team", arguments="ALIAS")
    versions.add_argument("alias", help="source to inspect")
    entries = action("entries", "list local draft IDs or cached shared entries", "--source team")
    entries.add_argument_group("Filter").add_argument(
        "--source", metavar="ALIAS", help="list entries from a shared source"
    )
    copy = action(
        "copy",
        "copy a shared entry to the local draft catalog",
        "team order-created",
        arguments="ALIAS KEY",
    )
    copy.add_argument("alias", help="source containing the entry")
    copy.add_argument("key", help="entry ID from catalog entries --source")
    init = action(
        "init",
        "create an empty catalog index in a directory",
        "./fixtures --id team-fixtures",
        arguments="DIRECTORY --id ID",
    )
    init.add_argument("directory", type=Path, help="folder for the index")
    init.add_argument_group("Catalog").add_argument(
        "--id",
        required=True,
        dest="catalog_id",
        metavar="ID",
        help="permanent lowercase catalog ID",
    )
    validate = action(
        "validate",
        "validate a catalog repository and its release hashes",
        "./fixtures",
        arguments="DIRECTORY",
    )
    validate.add_argument("directory", type=Path, help="folder containing the catalog index")
    checks = validate.add_argument_group("Validation")
    checks.add_argument(
        "--previous-index",
        type=Path,
        metavar="PATH",
        help="verify published releases against this index",
    )
    checks.add_argument(
        "--fail-on-warnings", action="store_true", help="return a failure if warnings are found"
    )
    publish = action(
        "publish",
        "prepare a review branch, release, or hosted bundle",
        "team --name Orders --notes Update --all --dry-run",
        arguments="ALIAS --name NAME --notes NOTES",
    )
    publish.add_argument("alias", help="destination catalog source")
    release = publish.add_argument_group("Release details")
    release.add_argument(
        "--id", dest="catalog_id", default="", help="catalog ID for the first release"
    )
    release.add_argument("--name", required=True, help="catalog display name")
    release.add_argument(
        "--bump",
        choices=("patch", "minor", "major"),
        default="patch",
        help="version bump (default: patch)",
    )
    release.add_argument("--minimum", default="0.0.0", help="minimum Burrow version")
    release.add_argument("--notes", required=True, help="release notes")
    selection = publish.add_argument_group(
        "Entries", "Choose one of --entry, --group, or --all."
    ).add_mutually_exclusive_group(required=True)
    selection.add_argument(
        "--entry", action="append", help="local entry ID, repeat to select entries"
    )
    selection.add_argument("--group", help="select entries from one local group")
    selection.add_argument("--all", action="store_true", help="select all local drafts")
    output = publish.add_argument_group("Delivery")
    output.add_argument("--output", type=Path, help="output directory for HTTPS or Artifactory")
    output.add_argument(
        "--direct", action="store_true", help="push directly instead of opening a Git review branch"
    )
    review = add_confirmation_options(publish)
    review.add_argument(
        "--acknowledge-warnings",
        action="store_true",
        help="confirm the warning review with --confirm",
    )
    tag = action(
        "tag",
        "tag the latest merged Git release",
        "team 1.2.0 --dry-run",
        arguments="ALIAS VERSION",
    )
    tag.add_argument("alias", help="Git catalog source")
    tag.add_argument("version", help="latest merged release to tag")
    add_confirmation_options(tag)
    return parser


def catalog_main(argv: list[str]) -> int:
    args = parser_for_catalogs().parse_args(argv)
    workspace = SharedCatalogs(args.config.expanduser())
    try:
        match args.action:
            case "list":
                print(
                    json.dumps(
                        [
                            dict(
                                alias=state.source.alias,
                                kind=state.source.kind,
                                version=state.current,
                                pin=state.pin,
                                startup=state.source.startup,
                            )
                            for state in workspace.sources()
                        ],
                        indent=2,
                    )
                )
            case "add":
                workspace.add(
                    CatalogSource(
                        args.alias,
                        args.kind,
                        args.url,
                        args.branch,
                        args.endpoint,
                        args.allow_direct,
                        not args.no_startup,
                    )
                )
                print("Source added. Run sync to review its catalog.")
            case "remove":
                workspace.remove(args.alias)
                print("Source and local cache removed.")
            case "startup":
                workspace.set_startup(args.alias, args.setting == "on")
            case "check":
                update = workspace.check(args.alias)
                print(f"Available release {update}." if update else "No update available.")
            case "sync" | "rollback":
                review = (
                    workspace.review(args.alias, args.version)
                    if args.action == "sync"
                    else workspace.review_rollback(args.alias, args.version)
                )
                print(review_text(review))
                if confirmed(args, "Apply this release?"):
                    workspace.apply(review)
                    print(f"Active release {review.bundle.version}.")
            case "versions":
                print("\n".join(workspace.versions(args.alias)))
            case "entries":
                if args.source:
                    bundle = workspace.cached(workspace.state(args.source))
                    entries = bundle.messages if bundle else ()
                else:
                    entries = workspace.catalog.entries()
                for entry in entries:
                    print(terminal_text(f"{entry.key}\t{entry.group}\t{entry.title}"))
            case "copy":
                draft = workspace.copy(args.alias, args.key)
                print(f"Copied to local draft {draft.key}.")
            case "init":
                init_directory(args.directory, args.catalog_id)
            case "validate":
                count, warnings = validate_directory(args.directory, args.previous_index)
                for warning in warnings:
                    print(warning)
                print(f"Validated {count} releases.")
                return int(bool(warnings) and args.fail_on_warnings)
            case "publish":
                keys: set[str] = set(args.entry or [])
                if args.all or args.group is not None:
                    keys = {
                        draft.key
                        for draft in workspace.catalog.entries()
                        if args.all or draft.group == args.group
                    }
                review = workspace.review_release(
                    args.alias,
                    catalog_id=args.catalog_id,
                    name=args.name,
                    bump=args.bump,
                    notes=args.notes,
                    minimum=args.minimum,
                    keys=keys,
                )
                print(review_text(review))
                if args.confirm and review.warnings and not args.acknowledge_warnings:
                    raise CatalogError(
                        "Review the warnings and pass --acknowledge-warnings to proceed."
                    )
                if confirmed(
                    args,
                    "Publish this release with the warnings shown?"
                    if review.warnings
                    else "Publish this release?",
                ):
                    print(workspace.publish(review, direct=args.direct, output=args.output))
            case "tag":
                print(terminal_text(f"Tag {args.version} on {args.alias}?"))
                if confirmed(args, "Push the tag?"):
                    print(workspace.tag(args.alias, args.version))
    except CatalogError as exc:
        print(terminal_text(str(exc)), file=sys.stderr)
        return 1
    except OSError, ValueError, sqlite3.Error:
        print(
            "Could not read or write the catalog. Check the directory and local settings.",
            file=sys.stderr,
        )
        return 1
    return 0
