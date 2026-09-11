"""Measured savings (M&V) and energy-performance contracts.

An M&V record closes the loop a retrofit opens: over a dated
period it carries the adjusted baseline, the actual consumption
and any routine adjustment, so saving is derived — baseline plus
adjustment minus actual — never asserted, and a negative saving
stays negative instead of being clamped to a flattering zero.
Against a completed package the record also derives the
realisation rate: measured saving against the package estimate
prorated over the period. Verification is second-person and dated
no earlier than the period end; only verified records count
toward building, portfolio and EPC figures.

An EPC contract guarantees an annual saving for one building from
one contractor over a term, for an annual fee. One building
carries at most one active guarantee at a time — overlapping
active contracts are refused — and the guarantee may not exceed
the building baseline.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import contractors, entity, errors, validate
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.retrofit_buildings import require_live_building
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import (
    ratio_bp,
    require_non_negative,
    require_positive,
)

from solvara.retrofit_mv_records import (
    MV_METHODS as MV_METHODS,
    MV_STATUSES as MV_STATUSES,
    MV_TRANSITIONS as MV_TRANSITIONS,
    EPC_STATUSES as EPC_STATUSES,
    EPC_TRANSITIONS as EPC_TRANSITIONS,
    _MV_SELECT as _MV_SELECT,
    _MV_SPEC as _MV_SPEC,
    mv_row as mv_row,
    period_days as period_days,
    saving_wh as saving_wh,
    present_mv as present_mv,
    get_mv as get_mv,
    list_mv as list_mv,
    add_mv as add_mv,
)


_MV_DECISION = entity.DatedDecision(
    anchor_column="period_end",
    audit_action="rbmv.status",
    before_code="verified_before_period_end",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="retrofit_mv_record",
    label="M&V record",
    message="M&V record {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="retrofit_mv_records",
    transitions=MV_TRANSITIONS,
)


def set_mv_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person, dated) / void."""
    target = validate.require_choice(status, MV_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=mv_row,
        get_one=get_mv,
        code=code,
        target=target,
        on=on,
        decision=_MV_DECISION,
    )


_EPC_SELECT = (
    "SELECT retrofit_epc_contracts.*, retrofit_buildings.code AS building_code,"
    " retrofit_buildings.baseline_energy_wh AS building_baseline_wh,"
    " contractors.code AS contractor_code FROM retrofit_epc_contracts"
    " JOIN retrofit_buildings"
    "   ON retrofit_buildings.id = retrofit_epc_contracts.building_id"
    " JOIN contractors"
    "   ON contractors.id = retrofit_epc_contracts.contractor_id"
)
_EPC_SPEC: entity.Spec = (
    "code",
    ("building", "building_code"),
    ("contractor", "contractor_code"),
    "guaranteed_annual_saving_wh",
    entity.kwh_field("guaranteed_annual_saving_kwh", "guaranteed_annual_saving_wh"),
    "annual_fee_cents",
    entity.cents_field("annual_fee_usd", "annual_fee_cents"),
    "starts_on",
    "ends_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
epc_row = entity.row_lookup(_EPC_SELECT, "retrofit_epc_contracts", "EPC contract")


def verified_saving_between(store: Store, building_id: int, starts_on: str, ends_on: str) -> int:
    """Verified M&V saving for periods inside [starts_on, ends_on]."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(baseline_wh + adjustment_wh - actual_wh), 0)"
            " AS saving FROM retrofit_mv_records"
            " WHERE building_id = ? AND status = 'verified'"
            " AND period_start >= ? AND period_end <= ?",
            (building_id, starts_on, ends_on),
        )
    )
    return int(row["saving"])


def present_epc(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _EPC_SPEC)
    starts = parse_day(str(row["starts_on"]), "starts_on")
    ends = parse_day(str(row["ends_on"]), "ends_on")
    presented["term_days"] = (ends - starts).days
    presented["guaranteed_bp_of_baseline"] = ratio_bp(
        int(row["guaranteed_annual_saving_wh"]),
        int(row["building_baseline_wh"]),
    )
    presented["verified_saving_wh"] = verified_saving_between(
        store, int(row["building_id"]), str(row["starts_on"]), str(row["ends_on"])
    )
    return presented


get_epc = entity.derived_presenter(epc_row, present_epc)
list_epc = entity.presenting_lister(
    "list_epc",
    _EPC_SELECT,
    _EPC_SPEC,
    "retrofit_epc_contracts.starts_on, retrofit_epc_contracts.code",
    (
        ("building_code", "retrofit_buildings.code", validate.optional_code),
        ("contractor_code", "contractors.code", validate.optional_code),
        (
            "status",
            "retrofit_epc_contracts.status",
            validate.choice_filter(EPC_STATUSES, "status"),
        ),
    ),
    get_epc,
)


def add_epc(
    store: Store,
    actor: str,
    *,
    code: str,
    building_code: str,
    contractor_code: str,
    guaranteed_annual_saving_wh: int,
    annual_fee_cents: int,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(guaranteed_annual_saving_wh, "guaranteed_annual_saving")
    require_non_negative(annual_fee_cents, "annual_fee")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_on {ends} must follow starts_on {starts}",
            code="window_inverted",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        building = require_live_building(store, building_code)
        baseline = int(building["baseline_energy_wh"])
        if baseline > 0 and guaranteed_annual_saving_wh > baseline:
            raise errors.ValidationError(
                f"guaranteed saving {guaranteed_annual_saving_wh} Wh exceeds"
                f" building {building_code} baseline {baseline} Wh",
                code="guarantee_exceeds_baseline",
            )
        contractor = contractors.contractor_row(store, contractor_code)
        if contractor["status"] != "active":
            raise errors.ConflictError(
                f"contractor {contractor_code} is {contractor['status']};"
                " an EPC needs an active contractor",
                code="contractor_not_active",
            )
        return entity.create_row(
            store,
            actor,
            table="retrofit_epc_contracts",
            label="EPC contract",
            values={
                "code": code,
                "building_id": building["id"],
                "contractor_id": contractor["id"],
                "guaranteed_annual_saving_wh": guaranteed_annual_saving_wh,
                "annual_fee_cents": annual_fee_cents,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="rbepc.add",
            entity="retrofit_epc_contract",
            detail=f"EPC for {building_code} by {contractor_code}",
            present_row=lambda s, c: get_epc(s, c),
        )


def _epc_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target != "active":
            return
        overlap = store.fetch_one(
            "SELECT code FROM retrofit_epc_contracts"
            " WHERE building_id = ? AND id != ? AND status = 'active'"
            " AND starts_on < ? AND ? < ends_on LIMIT 1",
            (row["building_id"], row["id"], row["ends_on"], row["starts_on"]),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"building {row['building_code']} already has active EPC"
                f" {overlap['code']} overlapping {code}",
                code="epc_overlap",
            )

    return guard


set_epc_status = entity.status_setter(
    EPC_STATUSES,
    table="retrofit_epc_contracts",
    label="EPC contract",
    lookup=epc_row,
    transitions=EPC_TRANSITIONS,
    audit_action="rbepc.status",
    entity="retrofit_epc_contract",
    get_one=get_epc,
    guard_factory=_epc_guard,
)

__all__ = [
    "EPC_STATUSES",
    "MV_METHODS",
    "MV_STATUSES",
    "add_epc",
    "add_mv",
    "epc_row",
    "get_epc",
    "get_mv",
    "list_epc",
    "list_mv",
    "mv_row",
    "period_days",
    "saving_wh",
    "set_epc_status",
    "set_mv_status",
    "verified_saving_between",
]
