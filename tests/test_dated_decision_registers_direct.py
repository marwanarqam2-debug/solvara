"""Direct pins for the declared verified-child dated decisions.

The battery-swap, CO2-concrete, waste-heat and offshore-hydrogen
child registers (checks, swaps, batches, runs) each restated the
same ``set_*_status`` body: validate the target, default the day,
check the transition, second-person verification no earlier than
the record's own anchor day, then apply and present. They now
declare a ``DatedDecision`` and ``dated_status_setter`` from
``entity_decisions``. These suites pin each declaration's fields
exactly (label, anchor, before-code, table, audit action, entity)
and run every decision through the shared setter against a real
store: verification lands ``verified_by``/``verified_on`` and its
audit entry, the recorder cannot verify their own record, a
verification day before the anchor refuses with the register's
own code, voiding needs no second person, and a verified record
is terminal.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from solvara import (
    bswap_checks,
    bswap_swaps,
    ccon_batches,
    ccon_checks,
    dcw_runs,
    dcw_water,
    ohp_marine_checks,
    ohp_runs,
)
from solvara.entity_decisions import DatedDecision, dated_status_setter
from solvara.errors import ConflictError, ValidationError
from solvara.store import Row, Store

# (module, decision, setter, statuses, label, anchor, before-code,
#  table, audit action, entity)
REGISTERS = [
    (
        bswap_checks,
        bswap_checks._CHECK_DECISION,
        bswap_checks.set_check_status,
        bswap_checks.CHECK_STATUSES,
        "safety check",
        "checked_on",
        "bswap_check_verified_before_check",
        "bswap_checks",
        "bswapcheck.status",
        "bswap_check",
    ),
    (
        bswap_swaps,
        bswap_swaps._SWAP_DECISION,
        bswap_swaps.set_swap_status,
        bswap_swaps.SWAP_STATUSES,
        "swap transaction",
        "swapped_on",
        "bswap_swap_verified_before_swap",
        "bswap_swaps",
        "bswapswap.status",
        "bswap_swap",
    ),
    (
        ccon_batches,
        ccon_batches._BATCH_DECISION,
        ccon_batches.set_batch_status,
        ccon_batches.BATCH_STATUSES,
        "concrete batch",
        "cured_on",
        "ccon_batch_verified_before_cure",
        "ccon_batches",
        "cconbatch.status",
        "ccon_batch",
    ),
    (
        ccon_checks,
        ccon_checks._CHECK_DECISION,
        ccon_checks.set_check_status,
        ccon_checks.CHECK_STATUSES,
        "chamber check",
        "checked_on",
        "ccon_check_verified_before_check",
        "ccon_checks",
        "cconcheck.status",
        "ccon_check",
    ),
    (
        dcw_runs,
        dcw_runs._RUN_DECISION,
        dcw_runs.set_run_status,
        dcw_runs.RUN_STATUSES,
        "delivery run",
        "ran_on",
        "dcw_run_verified_before_run",
        "dcw_runs",
        "dcwrun.status",
        "dcw_run",
    ),
    (
        dcw_water,
        dcw_water._CHECK_DECISION,
        dcw_water.set_check_status,
        dcw_water.CHECK_STATUSES,
        "water check",
        "checked_on",
        "dcw_water_verified_before_check",
        "dcw_water_checks",
        "dcwwater.status",
        "dcw_water_check",
    ),
    (
        ohp_marine_checks,
        ohp_marine_checks._CHECK_DECISION,
        ohp_marine_checks.set_check_status,
        ohp_marine_checks.CHECK_STATUSES,
        "marine safety check",
        "checked_on",
        "ohp_marine_check_verified_before_check",
        "ohp_marine_checks",
        "ohpmarine.status",
        "ohp_marine_check",
    ),
    (
        ohp_runs,
        ohp_runs._RUN_DECISION,
        ohp_runs.set_run_status,
        ohp_runs.RUN_STATUSES,
        "production run",
        "produced_on",
        "ohp_run_verified_before_production",
        "ohp_runs",
        "ohprun.status",
        "ohp_run",
    ),
]


@pytest.mark.parametrize(
    "module decision setter statuses label anchor before table audit entity",
    REGISTERS,
)
def test_decision_declaration_fields(
    module, decision, setter, statuses, label, anchor, before, table, audit, entity
) -> None:  # type: ignore[no-untyped-def]
    assert isinstance(decision, DatedDecision)
    assert decision.label == label
    assert decision.anchor_column == anchor
    assert decision.before_code == before
    assert decision.table == table
    assert decision.audit_action == audit
    assert decision.entity == entity
    assert decision.decisive == "verified"
    assert decision.by_column == "verified_by"
    assert decision.on_column == "verified_on"
    assert decision.date_label == "verified_on"
    assert decision.message == (
        f"{label} {{code}} was recorded by {{actor}};"
        " a second person must verify it"
    )
    assert statuses == ("recorded", "verified", "void")
    assert decision.transitions == {
        "recorded": ("verified", "void"),
        "verified": (),
        "void": (),
    }
    assert callable(setter)


@pytest.mark.parametrize(
    "module decision setter statuses label anchor before table audit entity",
    REGISTERS,
)
def test_setter_refuses_unknown_status_before_touching_store(
    module, decision, setter, statuses, label, anchor, before, table, audit, entity
) -> None:  # type: ignore[no-untyped-def]
    # Status validation precedes any store access, so a bogus
    # target is a typed refusal even with no database behind it.
    with pytest.raises(ValidationError) as exc:
        setter(None, "qa.lead", "X-01", "approved", "2027-01-11")  # type: ignore[arg-type]
    assert exc.value.code == "bad_choice"


def _seeded_store(tmp_path: Path, decision: DatedDecision) -> Store:
    """A store holding just the decision's table and the audit log."""
    store = Store(tmp_path / "decision.db")
    store.execute(
        "CREATE TABLE audit_log ("
        "id INTEGER PRIMARY KEY, at TEXT, actor TEXT, action TEXT,"
        " entity TEXT, entity_code TEXT, detail TEXT)"
    )
    store.execute(
        f"CREATE TABLE {decision.table} ("
        "id INTEGER PRIMARY KEY, code TEXT, status TEXT,"
        f" {decision.anchor_column} TEXT, created_by TEXT,"
        " verified_by TEXT, verified_on TEXT, updated_at TEXT)"
    )
    store.execute(
        f"INSERT INTO {decision.table}"  # noqa: S608 - declared table
        f" (id, code, status, {decision.anchor_column}, created_by)"
        " VALUES (1, 'X-01', 'recorded', '2027-01-10', 'ops.lead')"
    )
    return store


def _setter_for(store: Store, decision: DatedDecision):  # type: ignore[no-untyped-def]
    def lookup(s: Store, code: str) -> Row:
        row = s.fetch_one(f"SELECT * FROM {decision.table} WHERE code = ?", (code,))  # noqa: S608
        assert row is not None
        return row

    def get_one(s: Store, code: str) -> dict:  # type: ignore[type-arg]
        return dict(lookup(s, code))

    return dated_status_setter(
        ("recorded", "verified", "void"),
        lookup=lookup,
        get_one=get_one,
        decision=decision,
    )


@pytest.mark.parametrize(
    "module decision setter statuses label anchor before table audit entity",
    REGISTERS,
)
def test_verification_lands_companions_and_audit(
    tmp_path, module, decision, setter, statuses, label, anchor, before, table, audit, entity
) -> None:  # type: ignore[no-untyped-def]
    store = _seeded_store(tmp_path, decision)
    try:
        run = _setter_for(store, decision)
        presented = run(store, "qa.lead", "X-01", "verified", "2027-01-11")
        assert presented["status"] == "verified"
        assert presented["verified_by"] == "qa.lead"
        assert presented["verified_on"] == "2027-01-11"
        entries = store.fetch_all("SELECT * FROM audit_log")
        assert len(entries) == 1
        assert entries[0]["actor"] == "qa.lead"
        assert entries[0]["action"] == audit
        assert entries[0]["entity"] == entity
        assert entries[0]["entity_code"] == "X-01"
    finally:
        store.close()


@pytest.mark.parametrize(
    "module decision setter statuses label anchor before table audit entity",
    REGISTERS,
)
def test_verification_on_the_anchor_day_itself_passes(
    tmp_path, module, decision, setter, statuses, label, anchor, before, table, audit, entity
) -> None:  # type: ignore[no-untyped-def]
    store = _seeded_store(tmp_path, decision)
    try:
        run = _setter_for(store, decision)
        presented = run(store, "qa.lead", "X-01", "verified", "2027-01-10")
        assert presented["verified_on"] == "2027-01-10"
    finally:
        store.close()


@pytest.mark.parametrize(
    "module decision setter statuses label anchor before table audit entity",
    REGISTERS,
)
def test_recorder_cannot_verify_their_own_record(
    tmp_path, module, decision, setter, statuses, label, anchor, before, table, audit, entity
) -> None:  # type: ignore[no-untyped-def]
    store = _seeded_store(tmp_path, decision)
    try:
        run = _setter_for(store, decision)
        with pytest.raises(ConflictError) as exc:
            run(store, "ops.lead", "X-01", "verified", "2027-01-11")
        assert str(exc.value) == (
            f"{label} X-01 was recorded by ops.lead;"
            " a second person must verify it"
        )
        row = store.fetch_one(f"SELECT * FROM {table} WHERE code = 'X-01'")  # noqa: S608
        assert row is not None and row["status"] == "recorded"
        assert store.fetch_all("SELECT * FROM audit_log") == []
    finally:
        store.close()


@pytest.mark.parametrize(
    "module decision setter statuses label anchor before table audit entity",
    REGISTERS,
)
def test_verification_before_anchor_refuses_with_register_code(
    tmp_path, module, decision, setter, statuses, label, anchor, before, table, audit, entity
) -> None:  # type: ignore[no-untyped-def]
    store = _seeded_store(tmp_path, decision)
    try:
        run = _setter_for(store, decision)
        with pytest.raises(ValidationError) as exc:
            run(store, "qa.lead", "X-01", "verified", "2027-01-09")
        assert exc.value.code == before
        assert str(exc.value) == (
            f"verified_on 2027-01-09 precedes {anchor} 2027-01-10"
        )
        row = store.fetch_one(f"SELECT * FROM {table} WHERE code = 'X-01'")  # noqa: S608
        assert row is not None and row["status"] == "recorded"
        assert row["verified_by"] is None
    finally:
        store.close()


@pytest.mark.parametrize(
    "module decision setter statuses label anchor before table audit entity",
    REGISTERS,
)
def test_void_needs_no_second_person_and_sets_no_companions(
    tmp_path, module, decision, setter, statuses, label, anchor, before, table, audit, entity
) -> None:  # type: ignore[no-untyped-def]
    store = _seeded_store(tmp_path, decision)
    try:
        run = _setter_for(store, decision)
        presented = run(store, "ops.lead", "X-01", "void", "2027-01-09")
        assert presented["status"] == "void"
        assert presented["verified_by"] is None
        assert presented["verified_on"] is None
    finally:
        store.close()


@pytest.mark.parametrize(
    "module decision setter statuses label anchor before table audit entity",
    REGISTERS,
)
def test_verified_and_void_are_terminal(
    tmp_path, module, decision, setter, statuses, label, anchor, before, table, audit, entity
) -> None:  # type: ignore[no-untyped-def]
    store = _seeded_store(tmp_path, decision)
    try:
        run = _setter_for(store, decision)
        run(store, "qa.lead", "X-01", "verified", "2027-01-11")
        for target in ("verified", "void", "recorded"):
            with pytest.raises(ConflictError):
                run(store, "qa.lead", "X-01", target, "2027-01-12")
    finally:
        store.close()


@pytest.mark.parametrize(
    "module decision setter statuses label anchor before table audit entity",
    REGISTERS,
)
def test_bad_verification_day_names_verified_on(
    tmp_path, module, decision, setter, statuses, label, anchor, before, table, audit, entity
) -> None:  # type: ignore[no-untyped-def]
    store = _seeded_store(tmp_path, decision)
    try:
        run = _setter_for(store, decision)
        with pytest.raises(ValidationError) as exc:
            run(store, "qa.lead", "X-01", "verified", "11/01/2027")
        assert exc.value.code == "bad_date"
        assert "verified_on" in str(exc.value)
    finally:
        store.close()
