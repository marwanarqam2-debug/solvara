"""Entity helpers are imported from their defining modules.

``entity.py`` re-exports a shrinking remainder for modules not yet
migrated; the direct importers and the rare wall names must stay
migrated, and trimmed names must not creep back.

Round 72 trimmed the wall to 40, but later domain rounds grouped
the re-exports by defining module and let it regrow to 62 while
this guard went unrun. Round 105 migrated every zero- and
low-use name (17 of them) back to its defining module, bringing
the wall to 45, and re-pinned the bound there: lower it as more
modules migrate, never raise it. The wall had in fact regrown to
46 by round 111, which migrated the six lowest-use names
(``TransitionSpec``, ``transitioner``, ``require_status_change``,
``present_all``, ``CONFIRMED_VOID_STATUSES`` and
``CONFIRMED_LOCKED_LIFECYCLE``, 6-11 uses each) to direct imports
from their defining modules and re-pinned the bound at 40.
Round 123 migrated the next eight lowest-use names
(``CONFIRMED_LOCKED_STATUSES``, ``transition_binder``,
``DRAFT_LIFECYCLE``, ``DRAFT_STATUSES``, ``DRAFT_ACTIVE_LIFECYCLE``,
``second_person_dated_status``, ``PLANNED_ACTIVE_LIFECYCLE`` and
``update_row``, 12-21 uses each) across 104 caller modules and
re-pinned the bound at 32.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import solvara
from solvara import entity

_PACKAGE = Path(solvara.__file__).parent

# Names trimmed from the wall (round 72, then round 105): no
# module may reach them through entity, and entity must not
# re-export them again.
_TRIMMED = {
    "Field",
    "ACTIVE_SUSPENDED_LIFECYCLE",
    "ACTIVE_SUSPENDED_STATUSES",
    "PLANNED_TRANSITIONS",
    "PLANNED_WORK_LIFECYCLE",
    "PLANNED_WORK_STATUSES",
    "CONFIRMED_SETTLED_LIFECYCLE",
    "CONFIRMED_SETTLED_STATUSES",
    "CONFIRMED_VOID_LIFECYCLE",
    "activation_guard",
    "approve_row",
    "confirmed_lifecycle",
    "require_row_status",
    "row_presenter",
    "set_status",
    "transitioned",
    "two_state_status",
    "TransitionSpec",
    "transitioner",
    "require_status_change",
    "present_all",
    "CONFIRMED_VOID_STATUSES",
    "CONFIRMED_LOCKED_LIFECYCLE",
    "CONFIRMED_LOCKED_STATUSES",
    "transition_binder",
    "DRAFT_LIFECYCLE",
    "DRAFT_STATUSES",
    "DRAFT_ACTIVE_LIFECYCLE",
    "second_person_dated_status",
    "PLANNED_ACTIVE_LIFECYCLE",
    "update_row",
}

# Ops modules written after round 72 that still reach helpers
# through the wall. This set may only shrink: migrating one
# means deleting it here, and a new ops module must import from
# the defining modules instead of joining the set.
_OPS_ON_WALL = {
    "agri_ops.py",
    "dh_ops.py",
    "fpv_ops.py",
    "geo_ops.py",
    "geoheat_ops.py",
    "h2net_ops.py",
    "secondlife_ops.py",
    "smr_ops.py",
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
    on_wall = set()
    for path in sorted(_PACKAGE.glob("*_ops.py")):
        if path.name.startswith("cli_"):
            continue
        if not _entity_uses(path).isdisjoint(_REEXPORTED):
            on_wall.add(path.name)
    assert on_wall == _OPS_ON_WALL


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
    # 62 re-exports before round 105; 46 by round 111 (the guard
    # bound said 45), then 40 after migrating the six lowest-use
    # names, then 32 in round 123 after migrating the next eight.
    # Lower this bound as more modules migrate, never raise it.
    assert len(_REEXPORTED) <= 32
