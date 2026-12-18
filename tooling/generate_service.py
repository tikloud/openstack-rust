#!/usr/bin/env python3
"""Regenerate the OpenAPI Generator-owned Rust sources of a service client."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from normalize_spec import normalize, load


def find_rustfmt() -> str | None:
    rustfmt = shutil.which("rustfmt")
    if rustfmt:
        return rustfmt
    cargo_home = Path.home() / ".cargo" / "bin" / "rustfmt"
    return str(cargo_home) if cargo_home.exists() else None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", type=Path, default=Path("spec/openapi.yaml"))
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--package", required=True, help="Public Cargo package name")
    parser.add_argument("--service", help="Service key in services.json")
    parser.add_argument(
        "--generator",
        default=os.environ.get("OPENAPI_GENERATOR", "openapi-generator"),
        help="Command used to invoke OpenAPI Generator",
    )
    parser.add_argument("--skip-rustfmt", action="store_true")
    args = parser.parse_args()

    repo_root = args.repo_root.resolve()
    spec_path = (repo_root / args.spec).resolve() if not args.spec.is_absolute() else args.spec
    if not spec_path.exists():
        sys.exit(f"spec not found: {spec_path}")

    service = None
    if args.service:
        services_path = Path(__file__).with_name("services.json")
        services = json.loads(services_path.read_text(encoding="utf-8"))
        if args.service not in services:
            sys.exit(f"unknown service {args.service!r}")
        service = services[args.service]
        if args.package != service["crate"]:
            sys.exit(
                f"package {args.package!r} does not match services.json crate {service['crate']!r}"
            )

    with (repo_root / "Cargo.toml").open("rb") as handle:
        cargo = tomllib.load(handle)
    version = cargo["package"]["version"]

    spec = normalize(load(spec_path))
    if service and service.get("strip_path_prefix"):
        prefix = "/" + service["strip_path_prefix"].strip("/")
        rewritten = {}
        for path, item in spec.get("paths", {}).items():
            if path == prefix or path == prefix + "/":
                new_path = path[len(prefix):] or "/"
            elif path.startswith(prefix + "/"):
                new_path = path[len(prefix):]
            else:
                new_path = path
            if new_path in rewritten and new_path != path:
                continue
            rewritten[new_path] = item
        spec["paths"] = rewritten

    with tempfile.TemporaryDirectory(prefix="openstack-codegen-") as tmp:
        tmp_path = Path(tmp)
        normalized_path = tmp_path / "openapi.json"
        normalized_path.write_text(
            json.dumps(spec, separators=(",", ":"), ensure_ascii=False),
            encoding="utf-8",
        )
        output = tmp_path / "generated"
        properties = ",".join(
            [
                f"packageName={args.package}-generated",
                f"packageVersion={version}",
                "library=reqwest",
                "useSingleRequestParameter=true",
                "enumNameSuffix=Value",
                "hideGenerationTimestamp=true",
            ]
        )
        command = [
            *shlex.split(args.generator),
            "generate",
            "-g",
            "rust",
            "-i",
            str(normalized_path),
            "-o",
            str(output),
            "--skip-validate-spec",
            "--additional-properties",
            properties,
        ]
        print("+", " ".join(shlex.quote(part) for part in command))
        subprocess.run(command, check=True)

        source_root = output / "src"
        for directory in ("apis", "models"):
            generated = source_root / directory
            if not generated.is_dir():
                sys.exit(f"generator did not produce {generated}")
            destination = repo_root / "src" / directory
            if destination.exists():
                shutil.rmtree(destination)
            shutil.copytree(generated, destination)

    if not args.skip_rustfmt:
        rustfmt = find_rustfmt()
        if rustfmt:
            files = sorted((repo_root / "src" / "apis").glob("*.rs"))
            files += sorted((repo_root / "src" / "models").glob("*.rs"))
            subprocess.run(
                [rustfmt, "--edition", "2021", *map(str, files)],
                check=True,
            )
            print(f"formatted {len(files)} generated files")
    print("generated sources updated")


if __name__ == "__main__":
    main()
