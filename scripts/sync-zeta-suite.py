#!/usr/bin/env python3
"""Synchronize the linxira-zeta suite meta package with its components.

`linxira-zeta` has no upstream release asset of its own. Its version and
`depends` must follow the three component PKGBUILDs after `sync-upstream.py`
has refreshed them. This script is deliberately separate from
`sync-upstream.py`: the suite is a composition, not another remote package.

Usage:
    python3 scripts/sync-zeta-suite.py                 # dry-run
    python3 scripts/sync-zeta-suite.py --write         # apply
    python3 scripts/sync-zeta-suite.py --write --summary report.md
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SUITE = "linxira-zeta"
COMPONENTS = (
    "linxira-zeta-c-bin",
    "linxira-zeta-ide",
    "linxira-zeta-terminal",
)
DEPENDS_RE = re.compile(r"(?ms)^depends=\(.*?^\)")
TOKEN_RE = re.compile(r"'([^']*)'")


def read_assignment(text: str, key: str, label: str) -> str:
    match = re.search(rf"(?m)^{re.escape(key)}=(.*?)\s*$", text)
    if not match:
        raise ValueError(f"{label}: missing {key}=")
    return match.group(1).strip("'\"")


def version_tuple(version: str, label: str) -> tuple[int, ...]:
    try:
        parts = tuple(int(part) for part in version.split("."))
    except ValueError as error:
        raise ValueError(f"{label}: non-numeric version {version!r}") from error
    if not parts:
        raise ValueError(f"{label}: empty version")
    return parts


def desired_depends(versions: dict[str, str]) -> tuple[str, ...]:
    return tuple(f"{name}={versions[name]}" for name in COMPONENTS)


def render_depends(versions: dict[str, str]) -> str:
    lines = ["depends=("]
    lines.extend(f"  '{name}={versions[name]}'" for name in COMPONENTS)
    lines.append(")")
    return "\n".join(lines)


def current_depends(text: str) -> tuple[str, ...]:
    match = DEPENDS_RE.search(text)
    if not match:
        raise ValueError(f"{SUITE}: missing depends=(...) block")
    return tuple(TOKEN_RE.findall(match.group(0)))


def read_component_versions(root: Path) -> dict[str, str]:
    versions: dict[str, str] = {}
    for name in COMPONENTS:
        path = root / "packages" / name / "PKGBUILD"
        if not path.is_file():
            raise ValueError(f"{name}: missing {path}")
        versions[name] = read_assignment(path.read_text(encoding="utf-8"), "pkgver", name)
    return versions


def sync_suite(root: Path = REPO_ROOT, write: bool = False) -> dict[str, object]:
    suite_path = root / "packages" / SUITE / "PKGBUILD"
    if not suite_path.is_file():
        raise ValueError(f"{SUITE}: missing {suite_path}")
    text = suite_path.read_text(encoding="utf-8")
    current_version = read_assignment(text, "pkgver", SUITE)
    current_rel = read_assignment(text, "pkgrel", SUITE)
    versions = read_component_versions(root)

    candidates = [current_version, *versions.values()]
    target_version = max(candidates, key=lambda value: version_tuple(value, SUITE))
    wanted = desired_depends(versions)
    previous = current_depends(text)

    version_changed = target_version != current_version
    depends_changed = wanted != previous
    if not version_changed and not depends_changed:
        return {
            "package": SUITE,
            "status": "ok",
            "pkgver": current_version,
            "pkgrel": current_rel,
            "depends": list(wanted),
        }

    if version_changed:
        new_rel = "1"
    else:
        try:
            new_rel = str(int(current_rel) + 1)
        except ValueError as error:
            raise ValueError(f"{SUITE}: pkgrel is not an integer: {current_rel!r}") from error

    text, count = re.subn(rf"(?m)^pkgver=.*$", f"pkgver={target_version}", text, count=1)
    if count != 1:
        raise ValueError(f"{SUITE}: failed to replace pkgver")
    text, count = re.subn(rf"(?m)^pkgrel=.*$", f"pkgrel={new_rel}", text, count=1)
    if count != 1:
        raise ValueError(f"{SUITE}: failed to replace pkgrel")
    text, count = DEPENDS_RE.subn(render_depends(versions), text, count=1)
    if count != 1:
        raise ValueError(f"{SUITE}: failed to replace depends")

    if write:
        suite_path.write_text(text, encoding="utf-8")
    return {
        "package": SUITE,
        "status": "bump",
        "oldPkgver": current_version,
        "newPkgver": target_version,
        "oldPkgrel": current_rel,
        "newPkgrel": new_rel,
        "oldDepends": list(previous),
        "newDepends": list(wanted),
        "applied": write,
    }


def render_summary(result: dict[str, object]) -> str:
    if result["status"] == "ok":
        return f"- `{SUITE}`: 已是最新 (`{result['pkgver']}-{result['pkgrel']}`)\n"
    return (
        f"- `{SUITE}`: `{result['oldPkgver']}-{result['oldPkgrel']}` → "
        f"`{result['newPkgver']}-{result['newPkgrel']}` "
        f"({'已写入' if result.get('applied') else 'dry-run'})\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="apply the suite PKGBUILD update")
    parser.add_argument("--summary", help="append a Markdown summary to this file")
    parser.add_argument("--json", action="store_true", help="print one JSON result")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args()

    try:
        result = sync_suite(args.root, write=args.write)
    except Exception as error:  # fail the sync step; a broken suite is not publishable
        print(f"sync-zeta-suite: {error}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(render_summary(result), end="")
    if args.summary:
        summary = Path(args.summary)
        summary.parent.mkdir(parents=True, exist_ok=True)
        with summary.open("a", encoding="utf-8") as handle:
            handle.write(render_summary(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
