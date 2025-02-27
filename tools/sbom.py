#!/usr/bin/env python3
"""CycloneDX SBOM generation from the locked dependency graph.

Solvara itself has no runtime dependencies; everything in
``uv.lock`` is the dev/test/audit toolchain. The SBOM still lists
every locked package — with its sdist SHA-256 from the lockfile,
its PyPI package URL, whether it is a direct dev dependency or
transitive, and the dependency edges between locked packages — so
a release consumer can audit exactly what built and tested the
artifact they downloaded, and ``pip-audit`` findings can be mapped
back to a component.

The lockfile is parsed with a small block reader instead of
``tomllib`` so the tool runs on every Python the project supports
(3.10 has no ``tomllib``) and in the release job before the dev
extra is installed. Output is deterministic (sorted components, a
content-derived serial number, no wall-clock timestamp): the same
lockfile always produces byte-identical SBOM, which is what makes
``--check`` and release checksums meaningful.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any

_PACKAGE = re.compile(r"^\[\[package\]\]\s*$", re.MULTILINE)
_NAME = re.compile(r'^name = "([^"]+)"', re.MULTILINE)
_VERSION = re.compile(r'^version = "([^"]+)"', re.MULTILINE)
_SDIST = re.compile(r'^sdist = \{ url = "([^"]+)", hash = "sha256:([0-9a-f]+)"', re.MULTILINE)
_DEP_BLOCK = re.compile(r"^dependencies = \[(.*?)^\]", re.MULTILINE | re.DOTALL)
_DEP_NAME = re.compile(r'\{ name = "([^"]+)"')
_DEV_BLOCK = re.compile(
    r"^\[package\.optional-dependencies\]\ndev = \[(.*?)^\]", re.MULTILINE | re.DOTALL
)
_PROJECT_NAME = re.compile(r'^\[project\].*?^name = "([^"]+)"', re.MULTILINE | re.DOTALL)
_PROJECT_VERSION = re.compile(r'^\[project\].*?^version = "([^"]+)"', re.MULTILINE | re.DOTALL)


def _normalise(name: str) -> str:
    """PEP 503 normalised distribution name for package URLs."""
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_lock(text: str) -> list[dict[str, Any]]:
    """Locked packages: name, version, sdist url/hash, dependency names.

    Only the fields the SBOM needs are read; a package block with
    no name or version is a lockfile this tool does not understand
    and is refused rather than silently dropped from the SBOM.
    """
    packages: list[dict[str, Any]] = []
    blocks = _PACKAGE.split(text)[1:]
    for block in blocks:
        name = _NAME.search(block)
        version = _VERSION.search(block)
        if name is None or version is None:
            raise ValueError("uv.lock package block without name/version")
        sdist = _SDIST.search(block)
        deps = _DEP_BLOCK.search(block)
        dev = _DEV_BLOCK.search(block)
        packages.append(
            {
                "name": name.group(1),
                "version": version.group(1),
                "sdist_url": sdist.group(1) if sdist else None,
                "sdist_sha256": sdist.group(2) if sdist else None,
                "dependencies": sorted(set(_DEP_NAME.findall(deps.group(1)))) if deps else [],
                "dev_dependencies": sorted(set(_DEP_NAME.findall(dev.group(1)))) if dev else [],
            }
        )
    return packages


def _bom_ref(name: str, version: str) -> str:
    return f"pkg:pypi/{_normalise(name)}@{version}"


def build_sbom(lock_text: str, pyproject_text: str) -> dict[str, Any]:
    """The CycloneDX 1.5 document for one lockfile + project pair.

    The root component's version comes from ``pyproject.toml`` (the
    release tag is verified against it); the lockfile's own record
    of the project version can lag a version bump and must not
    label the SBOM with a stale release.
    """
    project = _PROJECT_NAME.search(pyproject_text)
    version = _PROJECT_VERSION.search(pyproject_text)
    if project is None or version is None:
        raise ValueError("pyproject.toml without project name/version")
    root_name, root_version = project.group(1), version.group(1)
    packages = parse_lock(lock_text)
    direct = {
        dep
        for package in packages
        if package["name"] == root_name
        for dep in package["dev_dependencies"]
    }
    components: list[dict[str, Any]] = []
    by_name: dict[str, list[str]] = {}
    for package in sorted(packages, key=lambda p: (_normalise(p["name"]), p["version"])):
        if package["name"] == root_name:
            continue
        ref = _bom_ref(package["name"], package["version"])
        by_name.setdefault(_normalise(package["name"]), []).append(ref)
        component: dict[str, Any] = {
            "type": "library",
            "bom-ref": ref,
            "name": package["name"],
            "version": package["version"],
            # Everything locked is dev toolchain: the runtime
            # package declares no dependencies at all.
            "scope": "optional",
            "purl": ref,
            "properties": [
                {"name": "solvara:group", "value": "dev"},
                {
                    "name": "solvara:direct",
                    "value": "true" if package["name"] in direct else "false",
                },
            ],
        }
        if package["sdist_sha256"]:
            component["hashes"] = [{"alg": "SHA-256", "content": package["sdist_sha256"]}]
        if package["sdist_url"]:
            component["externalReferences"] = [
                {"type": "distribution", "url": package["sdist_url"]}
            ]
        components.append(component)

    def refs_for(names: list[str]) -> list[str]:
        # A name can lock at two versions (marker-split); the edge
        # names every locked candidate rather than guessing which
        # marker a consumer's platform selects.
        return sorted({ref for name in names for ref in by_name.get(_normalise(name), [])})

    dependencies: list[dict[str, Any]] = [
        {"ref": _bom_ref(root_name, root_version), "dependsOn": refs_for(sorted(direct))}
    ]
    for package in sorted(packages, key=lambda p: (_normalise(p["name"]), p["version"])):
        if package["name"] == root_name:
            continue
        dependencies.append(
            {
                "ref": _bom_ref(package["name"], package["version"]),
                "dependsOn": refs_for(package["dependencies"]),
            }
        )
    serial_seed = json.dumps(
        {"root": [root_name, root_version], "components": components},
        sort_keys=True,
    )
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, serial_seed)}",
        "version": 1,
        "metadata": {
            "tools": [{"vendor": "solvara", "name": "tools/sbom.py", "version": root_version}],
            "component": {
                "type": "application",
                "bom-ref": _bom_ref(root_name, root_version),
                "name": root_name,
                "version": root_version,
                "purl": _bom_ref(root_name, root_version),
                "properties": [{"name": "solvara:runtime-dependencies", "value": "none"}],
            },
        },
        "components": components,
        "dependencies": dependencies,
    }


def validate_sbom(document: dict[str, Any]) -> list[str]:
    """Structural problems in an SBOM document (``[]`` when sound).

    The checks a consumer relies on: format/version markers, unique
    component refs, and every dependency edge pointing at a
    component (or the root) that the document actually declares.
    """
    problems: list[str] = []
    if document.get("bomFormat") != "CycloneDX":
        problems.append("bomFormat is not CycloneDX")
    if document.get("specVersion") != "1.5":
        problems.append("specVersion is not 1.5")
    refs = [str(c.get("bom-ref", "")) for c in document.get("components", [])]
    if len(refs) != len(set(refs)):
        problems.append("duplicate component bom-ref values")
    declared = set(refs)
    root = document.get("metadata", {}).get("component", {}).get("bom-ref")
    if root:
        declared.add(str(root))
    for edge in document.get("dependencies", []):
        if edge.get("ref") not in declared:
            problems.append(f"dependency ref not declared: {edge.get('ref')}")
        for target in edge.get("dependsOn", []):
            if target not in declared:
                problems.append(f"dependency target not declared: {target}")
    for component in document.get("components", []):
        for digest in component.get("hashes", []):
            content = str(digest.get("content", ""))
            if digest.get("alg") == "SHA-256" and not re.fullmatch(r"[0-9a-f]{64}", content):
                problems.append(f"bad SHA-256 for {component.get('name')}")
    return problems


def render(document: dict[str, Any]) -> str:
    """Canonical SBOM text: sorted keys, trailing newline."""
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a CycloneDX SBOM from uv.lock")
    parser.add_argument("--lock", default="uv.lock")
    parser.add_argument("--pyproject", default="pyproject.toml")
    parser.add_argument("--output", default="-", help="output path, or - for stdout")
    parser.add_argument(
        "--check",
        action="store_true",
        help="validate the generated SBOM (and --output file if it exists) instead of writing",
    )
    args = parser.parse_args(argv)
    try:
        document = build_sbom(
            Path(args.lock).read_text(encoding="utf-8"),
            Path(args.pyproject).read_text(encoding="utf-8"),
        )
    except (OSError, ValueError) as exc:
        print(f"sbom: {exc}", file=sys.stderr)
        return 2
    problems = validate_sbom(document)
    if problems:
        for problem in problems:
            print(f"sbom: {problem}", file=sys.stderr)
        return 1
    text = render(document)
    if args.check:
        if args.output != "-" and Path(args.output).exists():
            existing = Path(args.output).read_text(encoding="utf-8")
            if existing != text:
                print(f"sbom: {args.output} does not match the lockfile", file=sys.stderr)
                return 1
        digest = hashlib.sha256(text.encode()).hexdigest()
        print(f"sbom ok: {len(document['components'])} components sha256 {digest[:12]}")
        return 0
    if args.output == "-":
        sys.stdout.write(text)
    else:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
