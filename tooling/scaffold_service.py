#!/usr/bin/env python3
"""Create a service-client repository from the shared template and generate it."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates" / "service"
PROJECT = "0123456789abcdef0123456789abcdef"

CONFIG = {
    "keystone": ("identity.example.com", "v3", "https://identity.example.com"),
    "glance": ("image.example.com", "", "https://image.example.com"),
    "nova": (
        "compute.example.com",
        "v2.1",
        f"https://compute.example.com/v2.1/{PROJECT}",
    ),
    "placement": ("placement.example.com", "", "https://placement.example.com"),
    "neutron": ("network.example.com", "v2.0", "https://network.example.com"),
    "cinder": (
        "block.example.com",
        f"v3/{PROJECT}",
        f"https://block.example.com/v3/{PROJECT}",
    ),
    "swift": (
        "object.example.com",
        f"v1/AUTH_{PROJECT}",
        "https://object.example.com",
    ),
    "ironic": ("ironic.example.com", "", "https://ironic.example.com"),
    "octavia": ("loadbalancer.example.com", "", "https://loadbalancer.example.com"),
    "designate": ("dns.example.com", "", "https://dns.example.com"),
    "manila": (
        "share.example.com",
        f"v2/{PROJECT}",
        f"https://share.example.com/v2/{PROJECT}",
    ),
    "barbican": ("keymanager.example.com", "", "https://keymanager.example.com"),
    "magnum": ("container.example.com", "", "https://container.example.com"),
    "cyborg": ("accelerator.example.com", "", "https://accelerator.example.com"),
}

NOTES = {
    "keystone": (
        "Keystone tokens are returned in the `X-Subject-Token` response header. "
        "Use the hand-written `auth::KeystoneAuth` provider in this crate to "
        "authenticate, populate the catalog and refresh the token. The `/v3` "
        "prefix is removed from catalog endpoints because generated paths "
        "already include it."
    ),
    "nova": (
        "Compute request paths include `/v2.1/{project_id}`. The generated paths "
        "omit that prefix, and `Client` inserts the project ID from the token "
        "(or `SessionConfig.project_id`) between the version and the operation "
        "path. Use a project-scoped token."
    ),
    "cinder": (
        "Block Storage request paths include `/v3/{project_id}`. The generated "
        "paths omit that prefix, and `Client` inserts the project ID from the "
        "token (or `SessionConfig.project_id`) between the version and the "
        "operation path. Use a project-scoped token."
    ),
    "swift": (
        "The object-store catalog endpoint normally includes the account, for "
        "example `/v1/AUTH_<project>`. The generated API paths also include "
        "`{account}`, so `Client` resolves the service root and the generated "
        "operations receive the account explicitly."
    ),
    "manila": (
        "Manila's generated paths are relative to the versioned/project-scoped "
        "endpoint, so the catalog endpoint is used unchanged as the base URL."
    ),
}


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "tikloud-openstack-rust"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def render(text: str, values: dict[str, str]) -> str:
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("service", choices=sorted(json.loads((HERE / "services.json").read_text())))
    parser.add_argument("--output-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--toolkit-sha", required=True)
    parser.add_argument("--core-tag", default=None)
    parser.add_argument("--upstream-commit", default="main")
    parser.add_argument("--generator", default=os.environ.get("OPENAPI_GENERATOR", "openapi-generator"))
    parser.add_argument("--skip-generate", action="store_true")
    args = parser.parse_args()

    services = json.loads((HERE / "services.json").read_text(encoding="utf-8"))
    release = json.loads((HERE / "openstack-release.json").read_text(encoding="utf-8"))
    core_tag = args.core_tag or f"v{release['core_version']}"
    service_key = args.service
    service_version = release["services"][service_key]
    service = services[service_key]
    target = (args.output_root / service["repo"]).resolve()
    if target.exists():
        sys.exit(f"refusing to overwrite existing directory: {target}")

    upstream_commit = args.upstream_commit
    if upstream_commit == "main":
        upstream_commit = subprocess.check_output(
            ["gh", "api", "repos/gtema/openstack/commits/main", "--jq", ".sha"], text=True
        ).strip()
    upstream_path = service["upstream_path"]
    spec_bytes = fetch(
        f"https://raw.githubusercontent.com/gtema/openstack/{upstream_commit}/{upstream_path}"
    )
    spec_digest = hashlib.sha256(spec_bytes).hexdigest()
    parsed_spec = yaml.safe_load(spec_bytes) or {}
    spec_info = parsed_spec.get("info", {}) if isinstance(parsed_spec, dict) else {}
    spec_version = str(spec_info.get("version", ""))
    spec_title = spec_info.get("title")

    target.mkdir(parents=True)
    for directory in (
        "src",
        "examples",
        "tests",
        "spec",
        ".github/workflows",
    ):
        (target / directory).mkdir(parents=True, exist_ok=True)

    values = {
        "service": service_key,
        "repo": service["repo"],
        "crate": service["crate"],
        "crate_ident": service["crate"].replace("-", "_"),
        "component_lower": service["component"].lower(),
        "display_name": service["display_name"],
        "core_tag": core_tag,
        "version": service_version,
        "openstack_release": release["series"],
        "toolkit_sha": args.toolkit_sha,
        "service_types": ", ".join(f'"{item}"' for item in service["service_types"]),
        "version_prefix": (
            f'Some("{service["version_prefix"]}")'
            if service.get("version_prefix")
            else "None"
        ),
        "upstream_repo": "gtema/openstack",
        "upstream_path": upstream_path,
        "spec_version": spec_version,
        "service_notes": NOTES.get(
            service_key,
            f"Catalog service type(s): `{', '.join(service['service_types'])}`. "
            f"Generated paths {'include' if service.get('version_prefix') else 'do not include'} "
            f"a service version prefix.",
        ),
        "extra_dependencies": "",
        "extra_dev_dependencies": "",
        "upload_dependencies": "",
    }
    if service_key == "keystone":
        values["extra_dependencies"] = (
            'async-trait = "0.1"\nsecrecy = "0.10"\nthiserror = "2"\n'
            'tokio = { version = "1", features = ["sync"] }'
        )
        values["extra_dev_dependencies"] = 'wiremock = "0.6"\n'
    if service.get("uploads"):
        values["upload_dependencies"] = (
            'tokio = { version = "1", features = ["fs"] }\n'
            'tokio-util = { version = "0.7", features = ["codec"] }\n'
        )

    mode = service["base_url_mode"]
    version = service.get("version_prefix")
    if mode == "project":
        base_url_body = (
            "        let root = self\n"
            "            .session\n"
            f'            .service_root(SERVICE_TYPES, "{version}")\n'
            "            .await?;\n"
            "        let project_id = self.session.project_id().await?;\n"
            f'        Ok(format!("{{root}}/{version}/{{project_id}}"))'
        )
    elif mode == "root":
        base_url_body = (
            "        self.session\n"
            "            .service_root(SERVICE_TYPES, API_VERSION_PREFIX.expect(\n"
            '                "services using a root base URL must define a version prefix",\n'
            "            ))\n"
            "            .await"
        )
    else:
        base_url_body = (
            "        self.session\n"
            "            .base_url(SERVICE_TYPES, API_VERSION_PREFIX)\n"
            "            .await"
        )
    values["base_url_body"] = base_url_body

    example_host, endpoint_path, expected_base = CONFIG[service_key]
    values.update(
        {
            "example_host": example_host,
            "endpoint_path": endpoint_path,
            "expected_base_path": expected_base,
        }
    )

    for relative in (
        "Cargo.toml",
        "src/lib.rs",
        "src/client.rs",
        "examples/basic.rs",
        "tests/client.rs",
        ".github/workflows/ci.yml",
        ".github/workflows/spec-update.yml",
        ".github/workflows/core-update.yml",
        ".github/workflows/release.yml",
        "README.md",
    ):
        template = (TEMPLATES / f"{relative}.tmpl").read_text(encoding="utf-8")
        (target / relative).write_text(render(template, values), encoding="utf-8")

    for relative in (".gitignore", "spec/openapi.yaml", ".github/dependabot.yml"):
        template = TEMPLATES / relative
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if relative == "spec/openapi.yaml":
            destination.write_bytes(spec_bytes)
        else:
            shutil.copy2(template, destination)

    shutil.copy2(HERE.parent / "LICENSE", target / "LICENSE")
    lock = {
        "repository": "gtema/openstack",
        "ref": "main",
        "commit": upstream_commit,
        "source_dir": str(Path(upstream_path).parent),
        "source_path": upstream_path,
        "versioned": service.get("versioned", True),
        "sha256": spec_digest,
        "spec_version": spec_version,
        "title": spec_title,
        "openstack_release": release["series"],
        "openstack_service_version": service_version,
    }
    (target / "spec" / "upstream.json").write_text(
        json.dumps(lock, indent=2) + "\n", encoding="utf-8"
    )

    if not args.skip_generate:
        subprocess.run(
            [
                sys.executable,
                str(HERE / "generate_service.py"),
                "--repo-root",
                str(target),
                "--package",
                service["crate"],
                "--service",
                service_key,
                "--generator",
                args.generator,
            ],
            check=True,
        )
    print(f"created {target}")


if __name__ == "__main__":
    main()
