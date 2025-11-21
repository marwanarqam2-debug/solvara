"""Module-layout guards from the round-96 quality pass.

Parallel rounds repeatedly split a large module two different ways
and merged both copies: the losing copy stayed in the tree,
unreachable and silently diverging from the canonical implementation
(second-life grades/contracts/claims, FPV gear/moorings, VPP market
CLI -- 2,252 lines in total). The same rounds let eleven migration
range modules grow past 500 lines. These guards pin the cleaned-up
layout so neither failure mode can quietly return:

- no module in the package exceeds 500 lines;
- every module is reachable from the CLI entry point, the package
  ``__init__`` or the test suite (no orphan duplicates);
- no two module-level functions share an exact body of eight or
  more lines, apart from the allowlisted thin status wrappers whose
  bodies differ only in the module constants they close over;
- every module carries a docstring naming its seam.
"""

from __future__ import annotations

import ast
import hashlib
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "solvara"
MAX_MODULE_LINES = 500
MIN_DUPLICATE_BODY_LINES = 8

# Thin second-person status wrappers: the body is the same call into
# entity.second_person_dated_status, parameterised by each module's
# own statuses, row lookup and decision record. Consolidating them
# would need a factory per module, which is longer than the wrapper.
ALLOWED_DUPLICATE_WRAPPERS = {
    frozenset({("brec_assays", "set_assay_status"), ("glith_assays", "set_assay_status")}),
    frozenset(
        {
            ("ccus_monitoring", "set_reading_status"),
            ("dh_readings", "set_reading_status"),
            ("ldts_readings", "set_reading_status"),
        }
    ),
    frozenset(
        {
            ("fpv_ops", "set_inspection_status"),
            ("phc_inspections", "set_inspection_status"),
            ("scp_inspections", "set_inspection_status"),
        }
    ),
}


def _modules() -> dict[str, Path]:
    return {path.stem: path for path in sorted(PACKAGE.glob("*.py"))}


def _imports(path: Path, known: set[str]) -> set[str]:
    """Package modules imported by one file, however they are spelled."""
    found: set[str] = set()
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            parts = node.module.split(".")
            if parts[0] != "solvara":
                continue
            if len(parts) > 1 and parts[1] in known:
                found.add(parts[1])
            else:
                found.update(alias.name for alias in node.names if alias.name in known)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "solvara" and len(parts) > 1 and parts[1] in known:
                    found.add(parts[1])
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            parts = node.value.split(".")
            if parts[0] == "solvara" and len(parts) > 1 and parts[1] in known:
                found.add(parts[1])
    return found


def test_no_module_exceeds_500_lines() -> None:
    oversized = {
        name: len(path.read_text().splitlines())
        for name, path in _modules().items()
        if len(path.read_text().splitlines()) > MAX_MODULE_LINES
    }
    assert oversized == {}, f"modules over {MAX_MODULE_LINES} lines: {oversized}"


def test_every_module_is_reachable() -> None:
    modules = _modules()
    known = set(modules)
    graph = {name: _imports(path, known) for name, path in modules.items()}
    roots = {"cli", "__init__"}
    for test_file in sorted((ROOT / "tests").glob("test_*.py")):
        roots.update(_imports(test_file, known))
    seen: set[str] = set()
    stack = sorted(roots & known)
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        stack.extend(graph[name] - seen)
    orphans = sorted(known - seen)
    assert orphans == [], (
        f"unreachable modules (parallel-split duplicates?): {orphans}; "
        "wire them in or delete them, do not leave a second copy"
    )


def test_no_exact_duplicate_function_bodies() -> None:
    groups: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for name, path in _modules().items():
        tree = ast.parse(path.read_text())
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            size = (node.end_lineno or node.lineno) - node.lineno + 1
            if size < MIN_DUPLICATE_BODY_LINES:
                continue
            body = ast.dump(ast.Module(body=node.body, type_ignores=[]))
            digest = hashlib.sha256(body.encode()).hexdigest()
            groups[digest].append((name, node.name))
    duplicates = {frozenset(members) for members in groups.values() if len(members) > 1}
    unexpected = duplicates - ALLOWED_DUPLICATE_WRAPPERS
    assert unexpected == set(), (
        f"exact duplicate function bodies: {sorted(map(sorted, unexpected))}; "
        "keep one canonical implementation and import it"
    )
    # The allowlist itself must not rot: every entry still duplicates.
    stale = ALLOWED_DUPLICATE_WRAPPERS - duplicates
    assert stale == set(), f"allowlisted wrappers no longer duplicate: {stale}"


def test_every_module_has_a_docstring() -> None:
    missing = [
        name
        for name, path in _modules().items()
        if not ast.get_docstring(ast.parse(path.read_text()))
    ]
    assert missing == [], f"modules without a docstring: {missing}"


def test_deleted_duplicate_modules_stay_deleted() -> None:
    """The round-96 orphans must not reappear from a parallel merge."""
    modules = _modules()
    for orphan in (
        "secondlife_grades",
        "secondlife_grading",
        "secondlife_contracts",
        "secondlife_claims",
        "fpv_gear",
        "fpv_moorings",
        "cli_vpp_market",
    ):
        assert orphan not in modules, f"{orphan} is back; use the canonical module"
    for canonical in (
        "secondlife_packs",
        "secondlife_modules",
        "secondlife_commercial",
        "secondlife_warranty",
        "fpv_equipment",
        "cli_vpp",
        "cli_vpp_ops",
    ):
        assert canonical in modules
