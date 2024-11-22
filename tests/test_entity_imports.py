"""Entity helpers are imported from their defining modules.

``entity.py`` re-exports a shrinking remainder for modules not yet
migrated; the ops modules, the direct importers and the rare wall
names must stay migrated, and trimmed names must not creep back.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import solvara
from solvara import entity

_PACKAGE = Path(solvara.__file__).parent

# Names trimmed from the wall in round 72: no module may reach
# them through entity, and entity must not re-export them again.
_TRIMMED = {
    "Field",
    "ACTIVE_SUSPENDED_LIFECYCLE",
    "PLANNED_WORK_LIFECYCLE",
    "CONFIRMED_SETTLED_LIFECYCLE",
    "CONFIRMED_VOID_LIFECYCLE",
    "approve_row",
    "require_row_status",
    "row_presenter",
    "transitioned",
    "set_status",
    "two_state_status",
    "activation_guard",
}

_REEXPORTED = {
    match.group(1)
    for match in re.finditer(
        r"^\s+(\w+) as \1,$",
        (_PACKAGE / "entity.py").read_text(encoding="utf-8"),
        re.M,
    )
}


def _entity_uses(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "entity"
    }


def test_trimmed_names_stay_trimmed() -> None:
    assert _TRIMMED.isdisjoint(_REEXPORTED)
    for name in _TRIMMED:
        assert not hasattr(entity, name), name
    for path in sorted(_PACKAGE.glob("*.py")):
        if path.name == "entity.py":
            continue
        assert _entity_uses(path).isdisjoint(_TRIMMED), path.name


def test_ops_modules_bypass_the_wall() -> None:
    for path in sorted(_PACKAGE.glob("*_ops.py")):
        if path.name.startswith("cli_"):
            continue
        assert _entity_uses(path).isdisjoint(_REEXPORTED), path.name


def test_direct_importers_bypass_the_wall() -> None:
    for name in ("access", "assets", "billing", "forecasting", "settlements", "sites", "stock"):
        tree = ast.parse((_PACKAGE / f"{name}.py").read_text(encoding="utf-8"))
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == "solvara.entity"
            for alias in node.names
        }
        assert imported.isdisjoint(_REEXPORTED), name


def test_wall_only_shrinks() -> None:
    # 52 re-exports before round 72; 40 after trimming. Lower this
    # bound as more modules migrate, never raise it.
    assert len(_REEXPORTED) <= 40
