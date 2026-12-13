"""Ensure the release tag matches the version of every artifact."""

import os
import re
import sys
from pathlib import Path

from packaging.utils import parse_sdist_filename, parse_wheel_filename
from packaging.version import Version

tag = os.environ.get("CI_COMMIT_TAG", "")
if not re.fullmatch(r"v(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", tag):
    sys.exit("Use a canonical release tag such as v0.1.0.")

directory = Path("dist")
wheels = list(directory.glob("*.whl"))
sdists = list(directory.glob("*.tar.gz"))
if len(wheels) != 1 or len(sdists) != 1:
    sys.exit("Expected exactly one wheel and one source distribution under dist/.")
wheel, sdist = wheels[0], sdists[0]
for path, metadata in (
    (wheel, parse_wheel_filename(wheel.name)),
    (sdist, parse_sdist_filename(sdist.name)),
):
    if metadata[:2] != ("burrow", Version(tag[1:])):
        sys.exit(f"{path.name} does not match release tag {tag}.")

print(f"Wheel and source distribution match {tag}.")
