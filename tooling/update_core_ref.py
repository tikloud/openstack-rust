#!/usr/bin/env python3
"""Bump the openstack-core git tag pinned in a service Cargo.toml."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

DEP_RE = re.compile(
    r'(openstack-core\s*=\s*\{[^}]*?tag\s*=\s*")([^"]+)(")', re.MULTILINE
)


def version_tuple(tag: str) -> tuple[int, ...]:
    match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", tag.strip())
    if not match:
        raise ValueError(f"not a semantic version tag: {tag!r}")
    return tuple(int(part) for part in match.groups())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cargo", type=Path, default=Path("Cargo.toml"))
    parser.add_argument("--latest", required=True)
    args = parser.parse_args()

    text = args.cargo.read_text(encoding="utf-8")
    match = DEP_RE.search(text)
    if not match:
        raise SystemExit("openstack-core git dependency with a tag was not found")
    current = match.group(2)
    if version_tuple(args.latest) <= version_tuple(current):
        print(f"current: {current} (latest release {args.latest})")
        return
    updated = DEP_RE.sub(rf"\g<1>{args.latest}\g<3>", text, count=1)
    args.cargo.write_text(updated, encoding="utf-8")
    print(f"updated: {current} -> {args.latest}")


if __name__ == "__main__":
    main()
