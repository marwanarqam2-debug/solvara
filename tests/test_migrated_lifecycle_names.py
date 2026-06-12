"""Semantics of the names migrated off the entity wall (round 123).

``CONFIRMED_LOCKED_STATUSES``, ``transition_binder``,
``DRAFT_LIFECYCLE``, ``DRAFT_STATUSES``, ``DRAFT_ACTIVE_LIFECYCLE``,
``second_person_dated_status``, ``PLANNED_ACTIVE_LIFECYCLE`` and
``update_row`` now import from ``entity_lifecycle`` /
``entity_decisions`` in every caller. Beyond the import guard,
these tests pin what the migrated names mean: lifecycle maps whose
targets stay inside their own status set, terminal states with no
exits, status tuples derived from the maps, and the two write
helpers' delegation and refusal shapes.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from solvara import entity, entity_decisions, entity_lifecycle
from solvara.entity_decisions import DatedDecision, second_person_dated_status
from solvara.entity_lifecycle import (
    CONFIRMED_LOCKED_STATUSES,
    DRAFT_ACTIVE_LIFECYCLE,
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
    PLANNED_ACTIVE_LIFECYCLE,
    transition_binder,
    update_row,
)
from solvara.errors import ConflictError, ValidationError

_MIGRATED_LIFECYCLE = [
    "CONFIRMED_LOCKED_STATUSES",
    "transition_binder",
    "DRAFT_LIFECYCLE",
    "DRAFT_STATUSES",
    "DRAFT_ACTIVE_LIFECYCLE",
    "PLANNED_ACTIVE_LIFECYCLE",
    "update_row",
]

_LIFECYCLES = {
    name: value
    for name, value in vars(entity_lifecycle).items()
    if name.endswith("_LIFECYCLE") and isinstance(value, dict)
}


@pytest.mark.parametrize("name", _MIGRATED_LIFECYCLE)
def test_migrated_names_live_in_entity_lifecycle(name: str) -> None:
    assert hasattr(entity_lifecycle, name)
    assert not hasattr(entity, name)


def test_second_person_dated_status_lives_in_entity_decisions() -> None:
    assert entity_decisions.second_person_dated_status is second_person_dated_status
    assert not hasattr(entity, "second_person_dated_status")


@pytest.mark.parametrize("name", sorted(_LIFECYCLES))
def test_lifecycle_targets_stay_inside_the_map(name: str) -> None:
    lifecycle = _LIFECYCLES[name]
    for source, targets in lifecycle.items():
        assert isinstance(source, str) and source
        for target in targets:
            assert target in lifecycle, (name, source, target)
            assert target != source, (name, source)


@pytest.mark.parametrize("name", sorted(_LIFECYCLES))
def test_lifecycle_has_a_terminal_state_and_no_dead_nonterminal(name: str) -> None:
    lifecycle = _LIFECYCLES[name]
    terminal = {status for status, targets in lifecycle.items() if not targets}
    assert terminal, name
    # Every non-terminal state can reach a terminal one: following
    # exits from any state must not cycle forever without an exit.
    for start in lifecycle:
        seen: set[str] = set()
        frontier = [start]
        reached_terminal = False
        while frontier:
            status = frontier.pop()
            if status in seen:
                continue
            seen.add(status)
            if status in terminal:
                reached_terminal = True
                break
            frontier.extend(lifecycle[status])
        assert reached_terminal, (name, start)


@pytest.mark.parametrize(
    ("statuses", "lifecycle"),
    [
        (DRAFT_STATUSES, DRAFT_LIFECYCLE),
        (CONFIRMED_LOCKED_STATUSES, entity_lifecycle.CONFIRMED_LOCKED_LIFECYCLE),
        (
            entity_lifecycle.DRAFT_ACTIVE_STATUSES,
            DRAFT_ACTIVE_LIFECYCLE,
        ),
        (
            entity_lifecycle.PLANNED_STATUSES,
            PLANNED_ACTIVE_LIFECYCLE,
        ),
    ],
)
def test_status_tuples_are_derived_from_lifecycle_keys(
    statuses: tuple[str, ...], lifecycle: dict[str, tuple[str, ...]]
) -> None:
    assert statuses == tuple(lifecycle)
    assert len(set(statuses)) == len(statuses)


def test_migrated_lifecycle_shapes_are_exact() -> None:
    assert DRAFT_STATUSES == ("draft", "active", "suspended", "expired", "terminated")
    assert DRAFT_LIFECYCLE["draft"] == ("active", "terminated")
    assert DRAFT_LIFECYCLE["expired"] == ()
    assert DRAFT_ACTIVE_LIFECYCLE["draft"] == ("active", "retired")
    assert PLANNED_ACTIVE_LIFECYCLE["planned"] == ("active", "retired")
    assert PLANNED_ACTIVE_LIFECYCLE["maintenance"] == ("active", "retired")
    assert CONFIRMED_LOCKED_STATUSES == ("draft", "confirmed", "locked")


class _FakeStore:
    """Store double recording executes; transaction is a no-op."""

    def __init__(self, row: dict[str, Any] | None = None) -> None:
        self.row = row or {}
        self.executed: list[tuple[str, tuple[object, ...]]] = []

    def execute(self, sql: str, params: tuple[object, ...]) -> None:
        self.executed.append((sql, params))

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield


def test_update_row_stamps_updated_at_by_default() -> None:
    store = _FakeStore()
    update_row(store, "sites", 7, {"status": "active"})  # type: ignore[arg-type]
    assert len(store.executed) == 1
    sql, params = store.executed[0]
    assert sql == "UPDATE sites SET status = ?, updated_at = ? WHERE id = ?"
    assert params[0] == "active"
    assert params[2] == 7
    # The stamp is a stored-format ISO-Z instant.
    assert isinstance(params[1], str) and params[1].endswith("Z")


def test_update_row_without_touch_writes_only_given_columns() -> None:
    store = _FakeStore()
    update_row(store, "sites", 7, {"status": "retired", "note": "x"}, touch=False)  # type: ignore[arg-type]
    sql, params = store.executed[0]
    assert sql == "UPDATE sites SET status = ?, note = ? WHERE id = ?"
    assert params == ("retired", "x", 7)


def test_update_row_refuses_empty_values() -> None:
    store = _FakeStore()
    with pytest.raises(ValidationError) as caught:
        update_row(store, "sites", 7, {})  # type: ignore[arg-type]
    assert caught.value.code == "unknown_column"
    assert store.executed == []


@pytest.mark.parametrize("table", ["not_a_table", "sites; DROP TABLE sites", ""])
def test_update_row_refuses_uncoded_table(table: str) -> None:
    store = _FakeStore()
    with pytest.raises((ValidationError, ValueError)):
        update_row(store, table, 7, {"status": "active"})  # type: ignore[arg-type]
    assert store.executed == []


def test_transition_binder_delegates_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    def fake_transitioned(store: object, actor: str, **kwargs: Any) -> dict[str, Any]:
        calls.append({"store": store, "actor": actor, **kwargs})
        return {"ok": True}

    monkeypatch.setattr(entity_lifecycle, "transitioned", fake_transitioned)
    lookup = object()
    move = transition_binder(
        lookup,  # type: ignore[arg-type]
        spec=None,
        table="access_permits",
        label="access permit",
        entity="access_permit",
    )
    store = _FakeStore()
    result = move(
        store,  # type: ignore[arg-type]
        "ops.lead",
        "AP-01",
        allowed_from=("draft",),
        target="active",
        audit_action="access_permit_activated",
    )
    assert result == {"ok": True}
    assert len(calls) == 1
    call = calls[0]
    assert call["actor"] == "ops.lead"
    assert call["lookup"] is lookup
    assert call["code"] == "AP-01"
    assert call["table"] == "access_permits"
    assert call["label"] == "access permit"
    assert call["entity"] == "access_permit"
    assert call["allowed_from"] == ("draft",)
    assert call["target"] == "active"
    assert call["audit_action"] == "access_permit_activated"


def _decision() -> DatedDecision:
    return DatedDecision(
        anchor_column="recorded_on",
        audit_action="thing_verified",
        before_code="verified_before_recorded",
        by_column="verified_by",
        date_label="verified_on",
        decisive="verified",
        entity="thing",
        label="thing",
        message="thing {code} needs a second person, not {actor}",
        on_column="verified_on",
        table="sites",
        transitions={"recorded": ("verified", "void"), "verified": (), "void": ()},
    )


def test_second_person_dated_status_refuses_same_person() -> None:
    row = {
        "id": 1,
        "code": "TH-01",
        "status": "recorded",
        "created_by": "ops.lead",
        "recorded_on": "2026-01-01",
    }
    store = _FakeStore(row)
    with pytest.raises(ConflictError):
        second_person_dated_status(
            store,  # type: ignore[arg-type]
            "ops.lead",
            lookup=lambda _store, _code: row,  # type: ignore[arg-type,return-value]
            get_one=lambda _store, _code: {"code": _code},
            code="TH-01",
            target="verified",
            on="2026-01-02",
            decision=_decision(),
        )
    assert store.executed == []


def test_second_person_dated_status_refuses_date_before_anchor() -> None:
    row = {
        "id": 1,
        "code": "TH-01",
        "status": "recorded",
        "created_by": "ops.lead",
        "recorded_on": "2026-01-10",
    }
    store = _FakeStore(row)
    with pytest.raises(ValidationError) as caught:
        second_person_dated_status(
            store,  # type: ignore[arg-type]
            "chief.engineer",
            lookup=lambda _store, _code: row,  # type: ignore[arg-type,return-value]
            get_one=lambda _store, _code: {"code": _code},
            code="TH-01",
            target="verified",
            on="2026-01-02",
            decision=_decision(),
        )
    assert caught.value.code == "verified_before_recorded"
    assert store.executed == []


def test_second_person_dated_status_refuses_illegal_transition() -> None:
    row = {
        "id": 1,
        "code": "TH-01",
        "status": "verified",
        "created_by": "ops.lead",
        "recorded_on": "2026-01-01",
    }
    store = _FakeStore(row)
    with pytest.raises(ConflictError):
        second_person_dated_status(
            store,  # type: ignore[arg-type]
            "chief.engineer",
            lookup=lambda _store, _code: row,  # type: ignore[arg-type,return-value]
            get_one=lambda _store, _code: {"code": _code},
            code="TH-01",
            target="void",
            on="2026-01-02",
            decision=_decision(),
        )
    assert store.executed == []
