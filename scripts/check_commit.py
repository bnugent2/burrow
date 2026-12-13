"""Validate a Conventional Commit subject from the commit-msg hook."""

import re
import sys
from pathlib import Path

subject = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
if not subject or not re.fullmatch(
    r"(?:feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(?:\([\w./-]+\))?!?: \S.*",
    subject[0],
):
    sys.exit("Use a Conventional Commit subject such as fix(stream): stop after disconnect.")
