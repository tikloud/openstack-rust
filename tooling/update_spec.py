#!/usr/bin/env python3
"""Resolve and download the newest upstream OpenAPI snapshot for a service."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

import yaml

VERSION_RE = re.compile(r"^v(\d+)\.(\d+)\.yaml$")


def gh_api(endpoint: str):
    env = os.environ.copy()
    token = env.get("GH_TOKEN") or env.get("GITHUB_TOKEN")
    if token:
        env["GH_TOKEN"] = token
    output = subprocess.check_output(
        ["gh", "api", endpoint], env=env, text=True
    )
    return json.loads(output)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    args = parser.parse_args()

    root = args.repo_root.resolve()
    spec_dir = root / "spec"
    lock_path = spec_dir / "upstream.json"
    spec_path = spec_dir / "openapi.yaml"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))

    upstream_repo = lock["repository"]
    upstream_ref = lock.get("ref", "main")
    commit = gh_api(f"repos/{upstream_repo}/commits/{upstream_ref}")["sha"]
    source_dir = lock["source_dir"]

    source_path = lock["source_path"]
    if lock.get("versioned", True):
        entries = gh_api(f"repos/{upstream_repo}/contents/{source_dir}?ref={commit}")
        versions = []
        for entry in entries:
            match = VERSION_RE.match(entry["name"])
            if match:
                versions.append((int(match.group(1)), int(match.group(2)), entry["name"]))
        if not versions:
            sys.exit(f"no versioned OpenAPI specs found in {upstream_repo}:{source_dir}")
        newest = max(versions)[2]
        source_path = f"{source_dir}/{newest}"
    elif not any(entry["name"] == Path(source_path).name for entry in gh_api(f"repos/{upstream_repo}/contents/{source_dir}?ref={commit}")):
        sys.exit(f"{source_path} does not exist in {upstream_repo}@{commit}")

    raw_url = f"https://raw.githubusercontent.com/{upstream_repo}/{commit}/{source_path}"
    request = urllib.request.Request(raw_url, headers={"User-Agent": "tikloud-openstack-rust"})
    with urllib.request.urlopen(request, timeout=60) as response:
        content = response.read()

    digest = hashlib.sha256(content).hexdigest()
    current_digest = hashlib.sha256(spec_path.read_bytes()).hexdigest() if spec_path.exists() else None
    if digest == current_digest:
        print(f"spec is current ({source_path} @ {commit[:12]})")
        return

    parsed = yaml.safe_load(content)
    information = parsed.get("info", {}) if isinstance(parsed, dict) else {}
    spec_path.write_bytes(content)
    lock.update(
        {
            "ref": upstream_ref,
            "commit": commit,
            "source_path": source_path,
            "sha256": digest,
            "spec_version": str(information.get("version", "")),
            "title": information.get("title"),
        }
    )
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    print(f"updated spec to {source_path} @ {commit[:12]} ({digest[:12]})")


if __name__ == "__main__":
    main()
