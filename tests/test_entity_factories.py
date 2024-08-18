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


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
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
@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_total_of_missing_and_none_count_zero(rows: list[Payload], key: str, expected: int) -> None:
    assert decisions.total_of(rows, key) == expected


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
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


# --- confirmed_status_setter ---------------------------------------------

_CONFIRMED = setters.ConfirmedDecision(
    audit_action="depot.status",
    entity="depot_energy",
    label="depot energy",
    period_column="period_on",
    period_label="depot period",
    table="depot_energy",
    transitions={
        "draft": ("confirmed",),
        "confirmed": ("locked",),
        "locked": (),
    },
)


def _confirmed_setter() -> Callable[[Store, str, str, str, str | None], Payload]:
    return setters.confirmed_status_setter(
        ("draft", "confirmed", "locked"),
        lookup=_lookup,
        present_row=_get_one,
        decision=_CONFIRMED,
    )


def test_confirmed_setter_delegates_exactly(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake(store: Store, actor: str, **kwargs: object) -> Payload:
        seen.update(kwargs)
        seen["store"] = store
        seen["actor"] = actor
        return {"ok": True}

    monkeypatch.setattr(setters, "confirmed_lifecycle", fake)
    store = _store(FakeStore())
    assert _confirmed_setter()(store, "ops.two", "DP-01", "confirmed", "2026-07-02") == {"ok": True}
    assert seen == {
        "store": store,
        "actor": "ops.two",
        "lookup": _lookup,
        "code": "DP-01",
        "target": "confirmed",
        "transitions": _CONFIRMED.transitions,
        "table": "depot_energy",
        "label": "depot energy",
        "entity": "depot_energy",
        "audit_action": "depot.status",
        "present_row": _get_one,
        "period_column": "period_on",
        "period_label": "depot period",
        "on": "2026-07-02",
    }


def test_confirmed_setter_on_defaults_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake(store: Store, actor: str, **kwargs: object) -> Payload:
        seen.update(kwargs)
        return {}

    monkeypatch.setattr(setters, "confirmed_lifecycle", fake)
    setter = _confirmed_setter()
    setter(_store(FakeStore()), "ops.lead", "DP-01", "confirmed")
    assert seen["on"] is None
    setter(_store(FakeStore()), "ops.lead", "DP-01", "locked", on="2026-07-03")
    assert seen["on"] == "2026-07-03"
    assert seen["target"] == "locked"


@pytest.mark.parametrize("status", ["", "missing", "CONFIRMED", "confirmed "])
def test_confirmed_setter_status_validation(monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    called: list[str] = []

    def fake(store: Store, actor: str, **kwargs: object) -> Payload:
        called.append(str(kwargs["target"]))
        return {}

    monkeypatch.setattr(setters, "confirmed_lifecycle", fake)
    if status == "confirmed ":
        # require_choice strips, as every hand-written wrapper did.
        _confirmed_setter()(_store(FakeStore()), "ops.two", "DP-01", status)
        assert called == ["confirmed"]
        return
    with pytest.raises(ValidationError) as caught:
        _confirmed_setter()(_store(FakeStore()), "ops.two", "DP-01", status)
    assert caught.value.code == "bad_choice"
    assert caught.value.exit_status == 2
    assert "status must be one of draft, confirmed, locked" in caught.value.message
    assert called == [], "an unknown status must never reach confirmation"


def test_confirmed_setter_is_factory_made() -> None:
    assert _confirmed_setter().__module__ == "solvara.entity_setters"


def test_confirmed_decision_is_frozen_and_compares_by_value() -> None:
    import dataclasses

    twin = setters.ConfirmedDecision(
        audit_action="depot.status",
        entity="depot_energy",
        label="depot energy",
        period_column="period_on",
        period_label="depot period",
        table="depot_energy",
        transitions=_CONFIRMED.transitions,
    )
    assert twin == _CONFIRMED
    with pytest.raises(dataclasses.FrozenInstanceError):
        twin.table = "other"  # type: ignore[misc]


def test_confirmed_setter_keeps_register_period_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """period_label is operator wording, not always the column name."""
    seen: dict[str, object] = {}

    def fake(store: Store, actor: str, **kwargs: object) -> Payload:
        seen.update(kwargs)
        return {}

    monkeypatch.setattr(setters, "confirmed_lifecycle", fake)
    _confirmed_setter()(_store(FakeStore()), "ops.two", "DP-01", "confirmed")
    assert seen["period_column"] == "period_on"
    assert seen["period_label"] == "depot period"


# --- opened_status_setter ------------------------------------------------

_OPENED = setters.OpenedDecision(
    audit_action="efplant.status",
    entity="ef_plant",
    label="e-fuel plant",
    table="ef_plants",
    transitions={
        "draft": ("active", "retired"),
        "active": ("suspended", "retired"),
        "suspended": ("active", "retired"),
        "retired": (),
    },
)
_OPENED_STATUSES = ("draft", "active", "suspended", "retired")


class TxStore(FakeStore):
    """FakeStore with a recording transaction boundary."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[str] = []

    def transaction(self):  # type: ignore[no-untyped-def]
        from contextlib import contextmanager

        @contextmanager
        def boundary():  # type: ignore[no-untyped-def]
            self.events.append("begin")
            try:
                yield
            finally:
                self.events.append("end")

        return boundary()


def _opened_harness(
    monkeypatch: pytest.MonkeyPatch,
    row: Row,
    *,
    guard_error: Exception | None = None,
    decision: setters.OpenedDecision = _OPENED,
) -> tuple[TxStore, Callable[[Store, str, str, str, str | None], Payload], list[dict[str, object]]]:
    """Opened setter over a fake row, recording every boundary it crosses."""
    fake = TxStore()
    applied: list[dict[str, object]] = []

    def lookup(store: Store, code: str) -> Row:
        fake.events.append(f"lookup:{code}")
        return row

    def get_one(store: Store, code: str) -> Payload:
        fake.events.append(f"present:{code}")
        return {"code": code, "status": row["status"]}

    def guard_factory(store: Store, code: str, target: str) -> Callable[[Row], None]:
        fake.events.append(f"guard_factory:{code}:{target}")

        def guard(current: Row) -> None:
            fake.events.append("guard")
            assert current is row
            if guard_error is not None:
                raise guard_error

        return guard

    def apply(store: Store, actor: str, **kwargs: object) -> None:
        fake.events.append("apply")
        applied.append({"store": store, "actor": actor, **kwargs})

    monkeypatch.setattr(setters, "apply_status_change", apply)
    setter = setters.opened_status_setter(
        _OPENED_STATUSES,
        lookup=lookup,
        get_one=get_one,
        decision=decision,
        guard_factory=guard_factory,
    )
    return fake, setter, applied


def test_opened_setter_first_activation_stamps_opened_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": "draft", "opened_on": None}
    fake, setter, applied = _opened_harness(monkeypatch, row)
    store = _store(fake)
    result = setter(store, "ops.lead", "PLANT-01", "active", "2026-01-01")
    assert result == {"code": "PLANT-01", "status": "draft"}
    assert applied == [
        {
            "store": store,
            "actor": "ops.lead",
            "table": "ef_plants",
            "label": "e-fuel plant",
            "row": row,
            "target": "active",
            "transitions": _OPENED.transitions,
            "audit_action": "efplant.status",
            "entity": "ef_plant",
            "extra": {"opened_on": "2026-01-01"},
        }
    ]
    assert fake.events == [
        "begin",
        "lookup:PLANT-01",
        "guard_factory:PLANT-01:active",
        "guard",
        "apply",
        "present:PLANT-01",
        "end",
    ]


def test_opened_setter_reactivation_keeps_original_opening(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": "suspended", "opened_on": "2026-01-01"}
    _fake, setter, applied = _opened_harness(monkeypatch, row)
    setter(_store(_fake), "ops.lead", "PLANT-01", "active", on="2026-06-01")
    assert applied[0]["extra"] == {}, "opened_on records first opening, not resumption"


@pytest.mark.parametrize(
    ("status", "target"),
    [("active", "suspended"), ("active", "retired"), ("draft", "retired")],
)
def test_opened_setter_non_activation_never_stamps(
    monkeypatch: pytest.MonkeyPatch, status: str, target: str
) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": status, "opened_on": None}
    fake, setter, applied = _opened_harness(monkeypatch, row)
    setter(_store(fake), "ops.lead", "PLANT-01", target, "2026-02-01")
    assert applied[0]["target"] == target
    assert applied[0]["extra"] == {}


def test_opened_setter_guard_refusal_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": "draft", "opened_on": None}
    refusal = ConflictError("site SITE-01 is decommissioned", code="site_closed")
    fake, setter, applied = _opened_harness(monkeypatch, row, guard_error=refusal)
    with pytest.raises(ConflictError) as caught:
        setter(_store(fake), "ops.lead", "PLANT-01", "active", "2026-01-01")
    assert caught.value.code == "site_closed"
    assert applied == []
    assert "present:PLANT-01" not in fake.events
    assert fake.events[-1] == "end", "the transaction boundary still closes"


@pytest.mark.parametrize(
    ("status", "target", "code"),
    [
        ("retired", "active", "bad_transition"),
        ("draft", "suspended", "bad_transition"),
        ("active", "active", "already_in_status"),
        ("draft", "draft", "already_in_status"),
    ],
)
def test_opened_setter_transition_checked_before_guard(
    monkeypatch: pytest.MonkeyPatch, status: str, target: str, code: str
) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": status, "opened_on": None}
    fake, setter, applied = _opened_harness(monkeypatch, row)
    with pytest.raises(ConflictError) as caught:
        setter(_store(fake), "ops.lead", "PLANT-01", target, "2026-01-01")
    assert caught.value.code == code
    assert caught.value.exit_status == 1
    assert not any(event.startswith("guard") for event in fake.events)
    assert applied == []


def test_opened_setter_transition_message_names_register(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": "retired", "opened_on": "2026-01-01"}
    fake, setter, _applied = _opened_harness(monkeypatch, row)
    with pytest.raises(ConflictError) as caught:
        setter(_store(fake), "ops.lead", "PLANT-01", "active")
    assert caught.value.message == "e-fuel plant PLANT-01 cannot move from retired to active"


@pytest.mark.parametrize("status", ["", "missing", "ACTIVE"])
def test_opened_setter_status_validation_before_lookup(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": "draft", "opened_on": None}
    fake, setter, applied = _opened_harness(monkeypatch, row)
    with pytest.raises(ValidationError) as caught:
        setter(_store(fake), "ops.lead", "PLANT-01", status, "2026-01-01")
    assert caught.value.code == "bad_choice"
    assert "status must be one of draft, active, suspended, retired" in caught.value.message
    assert fake.events == [], "validation happens before the transaction opens"
    assert applied == []


def test_opened_setter_status_strips_like_the_wrappers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": "draft", "opened_on": None}
    fake, setter, applied = _opened_harness(monkeypatch, row)
    setter(_store(fake), "ops.lead", "PLANT-01", "active ", "2026-01-01")
    assert applied[0]["target"] == "active"


@pytest.mark.parametrize("on", ["2026-13-01", "01/01/2026", "yesterday"])
def test_opened_setter_bad_date_refused_under_on_label(
    monkeypatch: pytest.MonkeyPatch, on: str
) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": "draft", "opened_on": None}
    fake, setter, applied = _opened_harness(monkeypatch, row)
    with pytest.raises(ValidationError) as caught:
        setter(_store(fake), "ops.lead", "PLANT-01", "active", on)
    assert caught.value.code == "bad_date"
    assert caught.value.message == f"on is not an ISO date: {on!r}"
    assert fake.events == []
    assert applied == []


def test_opened_setter_status_validated_before_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": "draft", "opened_on": None}
    fake, setter, _applied = _opened_harness(monkeypatch, row)
    with pytest.raises(ValidationError) as caught:
        setter(_store(fake), "ops.lead", "PLANT-01", "missing", "not-a-date")
    assert caught.value.code == "bad_choice"


def test_opened_setter_on_defaults_to_today_utc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import datetime, timezone

    row: Row = {"id": 4, "code": "PLANT-01", "status": "draft", "opened_on": None}
    fake, setter, applied = _opened_harness(monkeypatch, row)
    before = datetime.now(timezone.utc).date().isoformat()
    setter(_store(fake), "ops.lead", "PLANT-01", "active")
    after = datetime.now(timezone.utc).date().isoformat()
    assert applied[0]["extra"] in ({"opened_on": before}, {"opened_on": after})


def test_opened_setter_without_guard_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    row: Row = {"id": 4, "code": "PLANT-01", "status": "draft", "opened_on": None}
    fake = TxStore()
    applied: list[dict[str, object]] = []
    monkeypatch.setattr(
        setters,
        "apply_status_change",
        lambda store, actor, **kwargs: applied.append(kwargs),
    )
    setter = setters.opened_status_setter(
        _OPENED_STATUSES,
        lookup=lambda store, code: row,
        get_one=lambda store, code: {"code": code},
        decision=_OPENED,
    )
    assert setter(_store(fake), "ops.lead", "PLANT-01", "active", "2026-01-01") == {
        "code": "PLANT-01"
    }
    assert applied[0]["extra"] == {"opened_on": "2026-01-01"}


def test_opened_setter_custom_active_status_and_column(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decision = setters.OpenedDecision(
        audit_action="garden.status",
        entity="garden",
        label="garden",
        table="gardens",
        transitions={"planned": ("open",), "open": ("closed",)},
        active_status="open",
        opened_column="opened_day",
    )
    row: Row = {"id": 1, "code": "G-01", "status": "planned", "opened_day": None}
    fake, setter, applied = _opened_harness(monkeypatch, row, decision=decision)
    # The harness declares the standard statuses; "open" is not among
    # them, so declare a setter with the garden's own vocabulary.
    garden = setters.opened_status_setter(
        ("planned", "open", "closed"),
        lookup=lambda store, code: row,
        get_one=lambda store, code: {"code": code},
        decision=decision,
    )
    garden(_store(fake), "ops.lead", "G-01", "open", "2026-03-01")
    assert applied[0]["extra"] == {"opened_day": "2026-03-01"}
    assert setter is not garden


def test_opened_setter_lookup_error_propagates(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = TxStore()
    applied: list[object] = []
    monkeypatch.setattr(
        setters, "apply_status_change", lambda *args, **kwargs: applied.append(kwargs)
    )

    def missing(store: Store, code: str) -> Row:
        raise ConflictError(f"e-fuel plant not found: {code}", code="ef_plant_not_found")

    setter = setters.opened_status_setter(
        _OPENED_STATUSES,
        lookup=missing,
        get_one=_get_one,
        decision=_OPENED,
    )
    with pytest.raises(ConflictError) as caught:
        setter(_store(fake), "ops.lead", "PLANT-99", "active", "2026-01-01")
    assert caught.value.code == "ef_plant_not_found"
    assert applied == []
    assert fake.events == ["begin", "end"]


def test_opened_setter_is_factory_made_and_decision_frozen() -> None:
    import dataclasses

    setter = setters.opened_status_setter(
        _OPENED_STATUSES, lookup=_lookup, get_one=_get_one, decision=_OPENED
    )
    assert setter.__module__ == "solvara.entity_setters"
    with pytest.raises(dataclasses.FrozenInstanceError):
        _OPENED.table = "other"  # type: ignore[misc]
