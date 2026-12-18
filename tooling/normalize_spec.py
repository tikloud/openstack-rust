#!/usr/bin/env python3
"""Normalize OpenStack's OpenAPI 3.1 output for OpenAPI Generator's Rust target.

OpenStack encodes microversions and actions with large oneOf/anyOf unions. The
Rust generator cannot represent allOf/anyOf or several union shapes, and its
type arrays produce uncompilable models. This script flattens unions into
merged schemas, normalizes type arrays and removes unsupported security
schemes. The transformation is deterministic and does not modify the vendored
upstream specification.
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

import yaml


class Normalizer:
    def __init__(self, spec: dict):
        self.spec = spec
        self.schemas = spec.get("components", {}).get("schemas", {})

    def deref(self, ref: str, seen: int = 0) -> dict:
        if seen > 20 or not isinstance(ref, str):
            return {}
        name = ref.rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~")
        target = self.schemas.get(name)
        if not isinstance(target, dict):
            return {}
        if isinstance(target.get("$ref"), str):
            return self.deref(target["$ref"], seen + 1)
        return target

    def merge(self, branches: list, allof: bool = False) -> dict:
        objects = []
        nullable = False
        for branch in branches:
            if not isinstance(branch, dict):
                continue
            if isinstance(branch.get("$ref"), str):
                branch = copy.deepcopy(self.deref(branch["$ref"]))
            if not branch:
                continue
            if (
                branch.get("type") == "null"
                or branch.get("type") == ["null"]
                or ("const" in branch and branch.get("const") is None)
            ):
                nullable = True
                continue
            if any(key in branch for key in ("oneOf", "anyOf", "allOf")):
                branch = self.simplify(copy.deepcopy(branch))
            objects.append(branch)

        if not objects:
            out = {"type": "string"}
            if nullable:
                out["nullable"] = True
            return out

        object_like = all(
            ("properties" in obj or obj.get("type") == "object" or "additionalProperties" in obj)
            and "enum" not in obj
            for obj in objects
        )
        if object_like:
            properties = {}
            required_sets = []
            nullable = nullable or any(obj.get("nullable") for obj in objects)
            for obj in objects:
                for key, value in (obj.get("properties") or {}).items():
                    properties.setdefault(key, value)
                if isinstance(obj.get("required"), list):
                    required_sets.append(set(obj["required"]))
            out = {"type": "object"}
            if properties:
                out["properties"] = properties
            if required_sets:
                required = set.union(*required_sets)
                if not allof and len(required_sets) > 1:
                    required = set.intersection(*required_sets)
                if required:
                    out["required"] = sorted(required)
            if nullable:
                out["nullable"] = True
            return out

        array_like = all(obj.get("type") == "array" or "items" in obj for obj in objects)
        if array_like:
            out = copy.deepcopy(objects[0])
            for key in ("oneOf", "anyOf", "allOf"):
                out.pop(key, None)
            if nullable:
                out["nullable"] = True
            return out

        types = []
        for obj in objects:
            obj_type = obj.get("type")
            if isinstance(obj_type, list):
                obj_type = next((item for item in obj_type if item != "null"), "string")
            if isinstance(obj_type, str) and obj_type not in ("null",):
                types.append(obj_type)

        constants = [obj.get("const") for obj in objects if "const" in obj]
        mixed_constants = any(not isinstance(value, (int, float, bool)) for value in constants)
        if len(set(types)) > 1 or mixed_constants:
            out = {"type": "string"}
        else:
            out = copy.deepcopy(objects[0])
        for key in ("oneOf", "anyOf", "allOf"):
            out.pop(key, None)
        if nullable or len(objects) > 1:
            out["nullable"] = True
        for obj in objects:
            if isinstance(obj.get("enum"), list) and len(obj["enum"]) > 1:
                out["enum"] = obj["enum"]
                break
        return out

    def simplify(self, node):
        if isinstance(node, list):
            return [self.simplify(item) for item in node]
        if not isinstance(node, dict):
            return node

        for key, value in list(node.items()):
            if key not in ("oneOf", "anyOf", "allOf"):
                node[key] = self.simplify(value)

        node_type = node.get("type")
        if isinstance(node_type, list):
            non_null = [item for item in node_type if item != "null"]
            node["type"] = non_null[0] if non_null else "string"
            if len(node_type) > 1 or "null" in node_type:
                node["nullable"] = True
        elif node_type == "null":
            node["type"] = "string"
            node["nullable"] = True

        if "additionalProperties" in node and node.get("type") not in (None, "object"):
            del node["additionalProperties"]

        keyword = None
        for candidate in ("allOf", "oneOf", "anyOf"):
            if isinstance(node.get(candidate), list) and node[candidate]:
                keyword = candidate
                break
        if keyword:
            merged = self.merge(node[keyword], allof=keyword == "allOf")
            del node[keyword]
            for key, value in merged.items():
                node.setdefault(key, value)

        if isinstance(node.get("properties"), dict):
            for prop_name, prop_schema in list(node["properties"].items()):
                if not isinstance(prop_schema, dict):
                    continue
                prop = self.simplify(prop_schema)
                if "oneOf" in prop or "anyOf" in prop:
                    prop = self.merge(prop.get("oneOf") or prop.get("anyOf"))
                    prop.pop("oneOf", None)
                    prop.pop("anyOf", None)
                node["properties"][prop_name] = prop
        return node

    def run(self) -> dict:
        for name in list(self.schemas):
            self.schemas[name] = self.simplify(self.schemas[name])

        for key, value in self.spec.items():
            if key == "components":
                continue
            self.spec[key] = self.simplify(value)

        components = self.spec.get("components", {})
        for section, value in list(components.items()):
            if section in ("schemas", "securitySchemes"):
                continue
            components[section] = self.simplify(value)

        self._clean_security()
        return self.spec

    def _clean_security(self) -> None:
        components = self.spec.setdefault("components", {})
        schemes = components.get("securitySchemes", {})
        for name, value in list(schemes.items()):
            if value.get("type") not in ("apiKey", "http", "oauth2", "openIdConnect"):
                del schemes[name]

        def clean(node):
            if isinstance(node, dict):
                if isinstance(node.get("security"), list):
                    for requirement in node["security"]:
                        for name in list(requirement):
                            if name not in schemes:
                                del requirement[name]
                for value in node.values():
                    clean(value)
            elif isinstance(node, list):
                for item in node:
                    clean(item)

        clean(self.spec)


def normalize(spec: dict) -> dict:
    return Normalizer(copy.deepcopy(spec)).run()


def load(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        if path.suffix.lower() == ".json":
            return json.load(handle)
        return yaml.safe_load(handle)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    spec = normalize(load(args.input))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as handle:
        json.dump(spec, handle, separators=(",", ":"), ensure_ascii=False)


if __name__ == "__main__":
    main()
