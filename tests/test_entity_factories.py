"""Shared entity factories: dated setters, guards and report totals.

Round 99 consolidated three repeated register bodies into factories
(``dated_status_setter``, ``retirement_guard`` and
``active_row_guard``) and declared twenty-nine dated setters, seven
parent-row guards and six retirement guards as data. These tests pin
the factories directly -- exact delegation, error codes, messages
and check ordering -- because a drift here would silently change
every register that declares one, while each register's own suite
only samples its own codes once.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

import pytest

from solvara import entity
from solvara import entity_decisions as decisions
from solvara import entity_setters as setters
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store


class FakeStore:
    """Store stand-in recording fetch_one calls for guard factories."""

    def __init__(self, found: Row | None = None) -> None:
        self.found = found
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def fetch_one(self, sql: str, params: tuple[object, ...]) -> Row | None:
        self.calls.append((sql, params))
        return self.found


def _store(fake: FakeStore) -> Store:
    return cast(Store, fake)


_DECISION = decisions.DatedDecision(
    anchor_column="recorded_on",
    audit_action="reading.verify",
    before_code="verified_before_recorded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="reading",
    label="reading",
    message="reading {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="readings",
    transitions={"recorded": ("verified", "void"), "verified": ("locked",)},
)


def _lookup(store: Store, code: str) -> Row:
    return {"code": code, "status": "recorded"}


def _get_one(store: Store, code: str) -> Payload:
    return {"code": code}


# --- dated_status_setter -------------------------------------------------


def test_dated_setter_delegates_exactly(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake(store: Store, actor: str, **kwargs: object) -> Payload:
        seen.update(kwargs)
        seen["store"] = store
        seen["actor"] = actor
        return {"ok": True}

    monkeypatch.setattr(decisions, "second_person_dated_status", fake)
    setter = decisions.dated_status_setter(
        ("recorded", "verified", "void"),
        lookup=_lookup,
        get_one=_get_one,
        decision=_DECISION,
    )
    store = _store(FakeStore())
    assert setter(store, "ops.two", "RD-01", "verified", "2026-07-02") == {"ok": True}
    assert seen == {
        "store": store,
        "actor": "ops.two",
        "lookup": _lookup,
        "get_one": _get_one,
        "code": "RD-01",
        "target": "verified",
        "on": "2026-07-02",
        "decision": _DECISION,
    }


def test_dated_setter_on_defaults_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake(store: Store, actor: str, **kwargs: object) -> Payload:
        seen.update(kwargs)
        return {}

    monkeypatch.setattr(decisions, "second_person_dated_status", fake)
    setter = decisions.dated_status_setter(
        ("recorded", "void"), lookup=_lookup, get_one=_get_one, decision=_DECISION
    )
    setter(_store(FakeStore()), "ops.lead", "RD-01", "void")
    assert seen["on"] is None
    setter(_store(FakeStore()), "ops.lead", "RD-01", "void", on="2026-07-03")
    assert seen["on"] == "2026-07-03"


@pytest.mark.parametrize("status", ["", "missing", "VERIFIED", "verified "])
def test_dated_setter_status_validation(monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    called: list[str] = []

    def fake(store: Store, actor: str, **kwargs: object) -> Payload:
        called.append(str(kwargs["target"]))
        return {}

    monkeypatch.setattr(decisions, "second_person_dated_status", fake)
    setter = decisions.dated_status_setter(
        ("recorded", "verified"), lookup=_lookup, get_one=_get_one, decision=_DECISION
    )
    if status == "verified ":
        # require_choice strips, as every hand-written wrapper did.
        setter(_store(FakeStore()), "ops.two", "RD-01", status)
        assert called == ["verified"]
        return
    with pytest.raises(ValidationError) as caught:
        setter(_store(FakeStore()), "ops.two", "RD-01", status)
    assert caught.value.code == "bad_choice"
    assert caught.value.exit_status == 2
    assert "status must be one of recorded, verified" in caught.value.message
    assert called == [], "an unknown status must never reach the transition"


def test_dated_setter_is_factory_made() -> None:
    setter = decisions.dated_status_setter(
        ("recorded",), lookup=_lookup, get_one=_get_one, decision=_DECISION
    )
    assert setter.__module__ == "solvara.entity_decisions"


# --- active_row_guard ----------------------------------------------------


def _guard_for(status: str) -> Callable[..., Row]:
    return entity.active_row_guard(
        lambda store, code: {"code": code, "status": status},
        label="nexus system",
        terminal_status="retired",
        not_active_code="avnx_system_not_active",
        terminal_code="avnx_system_retired",
    )


@pytest.mark.parametrize("status", ["planned", "active", "suspended"])
def test_active_guard_passes_live_rows(status: str) -> None:
    row = _guard_for(status)(_store(FakeStore()), "NX-01")
    assert row == {"code": "NX-01", "status": status}


def test_active_guard_passes_active_when_required() -> None:
    row = _guard_for("active")(_store(FakeStore()), "NX-01", active=True)
    assert row["status"] == "active"


@pytest.mark.parametrize("status", ["planned", "suspended", "commissioning"])
def test_active_guard_refuses_non_active_when_required(status: str) -> None:
    with pytest.raises(ConflictError) as caught:
        _guard_for(status)(_store(FakeStore()), "NX-01", active=True)
    assert caught.value.code == "avnx_system_not_active"
    assert caught.value.exit_status == 1
    assert caught.value.message == f"nexus system NX-01 is {status}, not active"


def test_active_guard_refuses_terminal() -> None:
    with pytest.raises(ConflictError) as caught:
        _guard_for("retired")(_store(FakeStore()), "NX-01")
    assert caught.value.code == "avnx_system_retired"
    assert caught.value.message == "nexus system NX-01 is retired"


def test_active_guard_terminal_asked_as_active_reports_not_active() -> None:
    """Check ordering is part of the contract the wrappers had."""
    with pytest.raises(ConflictError) as caught:
        _guard_for("retired")(_store(FakeStore()), "NX-01", active=True)
    assert caught.value.code == "avnx_system_not_active"
    assert caught.value.message == "nexus system NX-01 is retired, not active"


def test_active_guard_uses_register_label_and_codes() -> None:
    guard = entity.active_row_guard(
        lambda store, code: {"code": code, "status": "withdrawn"},
        label="pool member",
        terminal_status="withdrawn",
        not_active_code="v2gagg_member_not_active",
        terminal_code="v2gagg_member_withdrawn",
    )
    with pytest.raises(ConflictError) as caught:
        guard(_store(FakeStore()), "MB-01")
    assert caught.value.code == "v2gagg_member_withdrawn"
    assert caught.value.message == "pool member MB-01 is withdrawn"


def test_active_guard_lookup_errors_propagate() -> None:
    def missing(store: Store, code: str) -> Row:
        raise ConflictError(f"nexus system not found: {code}", code="avnx_system_not_found")

    guard = entity.active_row_guard(
        missing,
        label="nexus system",
        terminal_status="retired",
        not_active_code="avnx_system_not_active",
        terminal_code="avnx_system_retired",
    )
    with pytest.raises(ConflictError) as caught:
        guard(_store(FakeStore()), "NX-99", active=True)
    assert caught.value.code == "avnx_system_not_found"


# --- retirement_guard ----------------------------------------------------


def _retirement() -> Callable[[Store, str, str], Callable[[Row], None]]:
    return decisions.retirement_guard(
        parent_status_column="storage_status",
        parent_code_column="storage_code",
        parent_label="storage site",
        parent_terminal_status="retired",
        parent_error_code="storage_site_retired",
        blocker_sql="SELECT code FROM readings WHERE well_id = ? ORDER BY code LIMIT 1",
        blocker_message="monitoring well {code} still has unverified reading {blocker}",
        blocker_error_code="monitor_readings_unverified",
    )


_ROW: Row = {"id": 7, "code": "MW-01", "storage_status": "active", "storage_code": "ST-01"}


def test_retirement_guard_activation_with_live_parent() -> None:
    fake = FakeStore(found={"code": "RD-01"})
    _retirement()(_store(fake), "MW-01", "active")(_ROW)
    assert fake.calls == [], "activation must not query blockers"


def test_retirement_guard_activation_with_terminal_parent() -> None:
    row = {**_ROW, "storage_status": "retired"}
    with pytest.raises(ConflictError) as caught:
        _retirement()(_store(FakeStore()), "MW-01", "active")(row)
    assert caught.value.code == "storage_site_retired"
    assert caught.value.exit_status == 1
    assert caught.value.message == "storage site ST-01 is retired"


def test_retirement_guard_retire_with_blocker() -> None:
    fake = FakeStore(found={"code": "RD-09"})
    with pytest.raises(ConflictError) as caught:
        _retirement()(_store(fake), "MW-01", "retired")(_ROW)
    assert caught.value.code == "monitor_readings_unverified"
    assert caught.value.message == ("monitoring well MW-01 still has unverified reading RD-09")
    assert fake.calls == [
        ("SELECT code FROM readings WHERE well_id = ? ORDER BY code LIMIT 1", (7,))
    ]


def test_retirement_guard_retire_without_blocker() -> None:
    fake = FakeStore(found=None)
    _retirement()(_store(fake), "MW-01", "retired")(_ROW)
    assert len(fake.calls) == 1


@pytest.mark.parametrize("target", ["planned", "suspended", "void", ""])
def test_retirement_guard_other_targets_are_noops(target: str) -> None:
    fake = FakeStore(found={"code": "RD-01"})
    row = {**_ROW, "storage_status": "retired"}
    _retirement()(_store(fake), "MW-01", target)(row)
    assert fake.calls == []


def test_retirement_guard_custom_targets_and_terminal() -> None:
    factory = decisions.retirement_guard(
        parent_status_column="site_status",
        parent_code_column="site_code",
        parent_label="site",
        parent_terminal_status="decommissioned",
        parent_error_code="site_closed",
        blocker_sql="SELECT code FROM batches WHERE line_id = ?",
        blocker_message="repurposing line {code} still has open batch {blocker}",
        blocker_error_code="line_batches_open",
        active_target="operating",
        retire_target="closed",
    )
    row: Row = {"id": 3, "site_status": "decommissioned", "site_code": "SITE-01"}
    with pytest.raises(ConflictError) as caught:
        factory(_store(FakeStore()), "LN-01", "operating")(row)
    assert caught.value.code == "site_closed"
    assert caught.value.message == "site SITE-01 is decommissioned"
    # The default target names no longer trigger either check.
    factory(_store(FakeStore(found={"code": "B-1"})), "LN-01", "active")(row)
    factory(_store(FakeStore(found={"code": "B-1"})), "LN-01", "retired")(row)


# --- status_guard, grouped_rows and report totals ------------------------


def test_status_guard_forbidden_and_required() -> None:
    rows = {"A": {"code": "A", "status": "retired"}, "B": {"code": "B", "status": "planned"}}
    guard = decisions.status_guard(
        lambda store, code: rows[code],
        "widget",
        forbidden={"retired": ("widget_retired", "is retired")},
        required=("active", "widget_not_active", ", not active"),
    )
    with pytest.raises(ConflictError) as caught:
        guard(_store(FakeStore()), "A")
    assert (caught.value.code, caught.value.message) == ("widget_retired", "widget A is retired")
    with pytest.raises(ConflictError) as caught:
        guard(_store(FakeStore()), "B")
    assert (caught.value.code, caught.value.message) == (
        "widget_not_active",
        "widget B is planned, not active",
    )


def test_status_guard_passes_and_defaults() -> None:
    guard = decisions.status_guard(
        lambda store, code: {"code": code, "status": "anything"}, "widget"
    )
    assert guard(_store(FakeStore()), "A")["status"] == "anything"


def test_grouped_rows_buckets_sorted_and_totalled_once() -> None:
    rows: list[Payload] = [
        {"month": "2026-02", "wh": 10},
        {"month": "2026-01", "wh": 5},
        {"month": "2026-02", "wh": 7},
    ]
    grouped = decisions.grouped_rows(
        rows, "month", lambda bucket: {"wh": decisions.total_of(bucket, "wh"), "n": len(bucket)}
    )
    assert grouped == [
        {"month": "2026-01", "wh": 5, "n": 1},
        {"month": "2026-02", "wh": 17, "n": 2},
    ]
    assert decisions.grouped_rows([], "month", lambda bucket: {}) == []


@pytest.mark.parametrize(
    ("rows", "key", "expected"),
    [
        ([], "wh", 0),
        ([{"wh": 5}], "wh", 5),
        ([{"wh": 5}, {"wh": None}, {}, {"wh": 0}], "wh", 5),
        ([{"wh": -3}, {"wh": 3}], "wh", 0),
    ],
)
def test_total_of_missing_and_none_count_zero(rows: list[Payload], key: str, expected: int) -> None:
    assert decisions.total_of(rows, key) == expected


def test_count_flag_and_count_where() -> None:
    rows: list[Payload] = [
        {"status": "verified", "flag": True},
        {"status": "recorded", "flag": False},
        {"status": "verified"},
        {"status": "void", "flag": 1},
    ]
    assert decisions.count_flag(rows, "flag") == 2
    assert decisions.count_where(rows, "status", "verified") == 2
    assert decisions.count_where(rows, "status", "missing") == 0
    assert decisions.count_flag([], "flag") == 0


# --- entity_setters declarations -----------------------------------------


def test_opened_decision_defaults_name_the_opening_stamp() -> None:
    decision = setters.OpenedDecision(
        audit_action="plant.status",
        entity="plant",
        label="plant",
        table="plants",
        transitions={"draft": ("active",), "active": ("retired",)},
    )
    assert decision.active_status == "active"
    assert decision.opened_column == "opened_on"
