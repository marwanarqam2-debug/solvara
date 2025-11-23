"""Lifecycle contract: every transition table is a sane state machine.

Registers declare their lifecycle as data -- a ``*_STATUSES`` tuple
and a ``*_TRANSITIONS`` dict mapping each status to the statuses it
may move to -- and the shared lifecycle helpers enforce it. A typo
in one table (a target that is not a status, a self-transition, a
status nothing can reach or leave) only surfaces when an operator
tries that exact move. These tests scan every declared table in
the package and hold the shape.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import solvara
from solvara.entity_lifecycle import check_transition
from solvara.errors import ConflictError

PACKAGE = Path(solvara.__file__).parent


def _transition_tables() -> list[tuple[str, str, dict[str, tuple[str, ...]]]]:
    """Unique (module, name, table) triples; re-exports deduped by identity."""
    tables: list[tuple[str, str, dict[str, tuple[str, ...]]]] = []
    seen: set[int] = set()
    for path in sorted(PACKAGE.glob("*.py")):
        module = importlib.import_module(f"solvara.{path.stem}")
        for name in sorted(dir(module)):
            if not name.endswith("_TRANSITIONS"):
                continue
            value = getattr(module, name)
            if not isinstance(value, dict) or id(value) in seen:
                continue
            seen.add(id(value))
            tables.append((path.stem, name, value))
    return tables


TABLES = _transition_tables()


def _paired_statuses(module_name: str, table_name: str) -> tuple[str, ...] | None:
    module = importlib.import_module(f"solvara.{module_name}")
    statuses = getattr(module, table_name.replace("_TRANSITIONS", "_STATUSES"), None)
    return tuple(statuses) if statuses is not None else None


def test_transition_tables_exist_in_force() -> None:
    assert len(TABLES) > 200, len(TABLES)


def test_no_self_transitions() -> None:
    offenders = [
        f"{module}.{name}: {status}"
        for module, name, table in TABLES
        for status, targets in table.items()
        if status in targets
    ]
    assert offenders == []


def test_transition_targets_are_unique() -> None:
    offenders = [
        f"{module}.{name}: {status} -> {targets}"
        for module, name, table in TABLES
        for status, targets in table.items()
        if len(targets) != len(set(targets))
    ]
    assert offenders == []


def test_keys_and_targets_are_declared_statuses() -> None:
    offenders: list[str] = []
    for module, name, table in TABLES:
        statuses = _paired_statuses(module, name)
        if statuses is None:
            continue
        declared = set(statuses)
        for status, targets in table.items():
            if status not in declared:
                offenders.append(f"{module}.{name}: key {status!r} not a status")
            for target in targets:
                if target not in declared:
                    offenders.append(f"{module}.{name}: target {target!r} not a status")
    assert offenders == []


def test_every_status_is_mentioned() -> None:
    """A status in neither keys nor targets can never be entered or left."""
    offenders: list[str] = []
    for module, name, table in TABLES:
        statuses = _paired_statuses(module, name)
        if statuses is None:
            continue
        mentioned = set(table) | {target for targets in table.values() for target in targets}
        for status in statuses:
            if status not in mentioned:
                offenders.append(f"{module}.{name}: orphan status {status!r}")
    assert offenders == []


def test_most_tables_have_a_terminal_status() -> None:
    """Cyclic lifecycles exist (storage, funds), but they are the
    exception: a table with no terminal status and no cycle back
    would strand rows in a status nothing can leave."""
    cyclic = 0
    paired = 0
    for module, name, table in TABLES:
        statuses = _paired_statuses(module, name)
        if statuses is None:
            continue
        paired += 1
        if all(table.get(status) for status in statuses):
            cyclic += 1
    assert paired > 200, paired
    assert cyclic < paired // 10, cyclic


def test_transition_values_are_tuples_of_statuses() -> None:
    for module, name, table in TABLES:
        for status, targets in table.items():
            assert isinstance(status, str), f"{module}.{name}"
            assert isinstance(targets, tuple), f"{module}.{name}: {status}"
            assert all(isinstance(target, str) for target in targets), f"{module}.{name}"


def test_status_names_are_snake_case() -> None:
    offenders: list[str] = []
    for module, name, table in TABLES:
        statuses = _paired_statuses(module, name) or ()
        for status in (*statuses, *table):
            if status != status.lower() or " " in status or not status:
                offenders.append(f"{module}.{name}: {status!r}")
    assert offenders == []


def test_check_transition_accepts_declared_and_refuses_rest() -> None:
    table = {"draft": ("active", "void"), "active": ("retired",), "void": (), "retired": ()}
    check_transition("widget", "W-01", "draft", "active", table)
    check_transition("widget", "W-01", "active", "retired", table)
    for current, target in (("draft", "retired"), ("void", "active"), ("active", "draft")):
        try:
            check_transition("widget", "W-01", current, target, table)
        except ConflictError as caught:
            assert caught.code == "bad_transition"
            assert caught.exit_status == 1
            assert f"cannot move from {current} to {target}" in caught.message
        else:  # pragma: no cover - the refusal is the assertion
            raise AssertionError(f"{current} -> {target} was allowed")
