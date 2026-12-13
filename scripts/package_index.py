"""Read, validate, and project the single Artifactory package index from pyproject.toml."""

from __future__ import annotations

import argparse
import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent

TARGETS = (
    (
        ROOT / "src/burrow/core/updates.py",
        re.compile(r'^(DEFAULT_INDEX = )(?:\(\s*)?"[^"]+"(?:\s*\))?', re.MULTILINE),
    ),
    (
        ROOT / "scripts/install-burrow.sh",
        re.compile(r'^(BURROW_INDEX_URL=)"[^"]+"', re.MULTILINE),
    ),
    (
        ROOT / "scripts/Install-Burrow.ps1",
        re.compile(r"^(\$BurrowIndexUrl = )'[^']+'", re.MULTILINE),
    ),
)


def validate_package_index(value: str) -> str:
    """Validate that the configured Artifactory index is a credential-free HTTPS /simple URL."""
    url = value.strip().rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[A-Za-z0-9._~/-]*)?", url):
        raise ValueError("package-index must be an HTTPS URL without credentials or queries.")
    parts = urlsplit(url)
    segments = parts.path.split("/")
    if ".." in segments or "." in segments or not parts.path.endswith("/simple"):
        raise ValueError("package-index must use a regular URL path ending in /simple.")
    return url


def read_package_index(root: Path = ROOT) -> str:
    """Return the validated package-index URL from [tool.burrow] in pyproject.toml."""
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    burrow = data.get("tool", {}).get("burrow", {})
    raw = burrow.get("package-index", "")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Set [tool.burrow].package-index in pyproject.toml.")
    return validate_package_index(raw)


def _replace(path: Path, pattern: re.Pattern[str], index: str) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8")
    quote = "'" if path.suffix == ".ps1" else '"'
    formatted = (
        f'(\n    "{index}"\n)'
        if path.suffix == ".py" and len(index) > 82
        else f"{quote}{index}{quote}"
    )
    updated, count = pattern.subn(rf"\1{formatted}", text)
    if count != 1:
        raise ValueError(f"{path} must contain exactly one package index definition.")
    return text, updated


def sync_package_index(root: Path = ROOT) -> list[Path]:
    """Write [tool.burrow].package-index into all projected files, returning changed paths."""
    index = read_package_index(root)
    changed: list[Path] = []
    for path, pattern in TARGETS:
        rel = path.relative_to(ROOT)
        target = root / rel
        original, updated = _replace(target, pattern, index)
        if original != updated:
            target.write_text(updated, encoding="utf-8")
            changed.append(rel)
    return changed


def check_package_index(root: Path = ROOT) -> list[Path]:
    """Return any projected files whose package index differs from pyproject.toml."""
    index = read_package_index(root)
    drifted: list[Path] = []
    for path, pattern in TARGETS:
        rel = path.relative_to(ROOT)
        target = root / rel
        original, updated = _replace(target, pattern, index)
        if original != updated:
            drifted.append(rel)
    return drifted


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sync", action="store_true", help="update projected files in place")
    args = parser.parse_args()
    if args.sync:
        changed = sync_package_index()
        print("Updated:" if changed else "Already in sync.", *map(str, changed))
        return
    drifted = check_package_index()
    if drifted:
        paths = ", ".join(map(str, drifted))
        raise SystemExit(f"Package index out of sync in: {paths}. Run `just sync-package-index`.")
    print(f"Package index in sync: {read_package_index()}")


if __name__ == "__main__":
    main()
