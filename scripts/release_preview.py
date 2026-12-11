"""Preview release notes without changing tags or committing files."""

import argparse
import os
import subprocess
import sys

from packaging.version import Version


def cliff(*args: str, capture: bool = False) -> str:
    result = subprocess.run(["git-cliff", *args], check=True, text=True, capture_output=capture)  # noqa: S603, S607 - pinned developer tool
    return result.stdout.strip() if capture else ""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notes", action="store_true")
    args = parser.parse_args()
    head = subprocess.run(  # noqa: S603 - fixed trusted git arguments
        ["git", "rev-parse", "--verify", "HEAD"],  # noqa: S607 - Git from the developer toolchain
        capture_output=True,
        check=False,
    )
    if head.returncode:
        sys.exit("Release previews need Git history.")
    if args.notes:
        tag = os.environ.get("CI_COMMIT_TAG", "")
        if not tag.startswith("v") or str(Version(tag[1:])) != tag[1:]:
            sys.exit("Set CI_COMMIT_TAG to the Git release tag.")
        cliff("--latest", "--strip", "header", "--output", "release-notes.md")
        return
    tag = cliff("--bumped-version", capture=True)
    print(f"Next release: {tag}", flush=True)
    cliff("--unreleased", "--tag", tag, "--strip", "header")


if __name__ == "__main__":
    main()
