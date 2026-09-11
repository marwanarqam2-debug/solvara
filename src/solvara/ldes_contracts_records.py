"""LDES capacity contracts and degradation/augmentation works.

Split from ``ldes_contracts`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ldes_contracts``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.entity_lifecycle import (
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
    PLANNED_WORK_LIFECYCLE,
    PLANNED_WORK_STATUSES,
)
from solvara.errors import ConflictError, ValidationError
from solvara.ldes import require_live_unit, unit_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_bp, require_non_negative, require_positive

CONTRACT_STATUSES = DRAFT_STATUSES
CONTRACT_TRANSITIONS = DRAFT_LIFECYCLE
AUGMENTATION_KINDS = ("augmentation", "refurbishment", "capacity_test", "degradation_assessment")
AUGMENTATION_STATUSES = PLANNED_WORK_STATUSES
AUGMENTATION_TRANSITIONS = PLANNED_WORK_LIFECYCLE

_CONTRACT_SELECT = (
    "SELECT ldes_contracts.*, ldes_units.code AS unit_code, sites.code AS site_code"
    " FROM ldes_contracts JOIN ldes_units ON ldes_units.id = ldes_contracts.unit_id"
    " JOIN sites ON sites.id = ldes_units.site_id"
)
_CONTRACT_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "counterparty",
    "contracted_power_w",
    entity.kw_field("contracted_power_kw", "contracted_power_w"),
    "contracted_capacity_wh",
    entity.kwh_field("contracted_capacity_kwh", "contracted_capacity_wh"),
    "starts_on",
    "ends_on",
    "monthly_fee_cents",
    entity.cents_field("monthly_fee", "monthly_fee_cents"),
    ("annual_fee_cents", lambda r: int(r["monthly_fee_cents"]) * 12),
    "availability_target_bp",
    entity.bp_field("availability_target", "availability_target_bp"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
contract_row = entity.row_lookup(_CONTRACT_SELECT, "ldes_contracts", "ldes contract")
get_contract = entity.presenter(contract_row, _CONTRACT_SPEC)
list_contracts = entity.lister(
    "list_contracts",
    _CONTRACT_SELECT,
    _CONTRACT_SPEC,
    "ldes_contracts.starts_on, ldes_contracts.code",
    (
        ("unit_code", "ldes_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "ldes_contracts.status", validate.choice_filter(CONTRACT_STATUSES, "status")),
    ),
)


def add_contract(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    counterparty: str,
    contracted_power_w: int,
    contracted_capacity_wh: int,
    starts_on: str,
    ends_on: str,
    monthly_fee_cents: int = 0,
    availability_target_bp: int = 9_500,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    counterparty = validate.require_name(counterparty, "counterparty")
    require_positive(contracted_power_w, "contracted_power")
    require_positive(contracted_capacity_wh, "contracted_capacity")
    require_non_negative(monthly_fee_cents, "monthly_fee")
    require_bp(availability_target_bp, "availability_target", positive=True)
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise ValidationError("contract end must be after its start", code="bad_period")
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = require_live_unit(store, unit_code)
        if contracted_power_w > int(unit["discharge_power_w"]):
            raise ValidationError(
                f"contracted power {contracted_power_w} W exceeds the discharge"
                f" rating {unit['discharge_power_w']} W of unit {unit_code}",
                code="power_above_rated",
            )
        if contracted_capacity_wh > int(unit["current_capacity_wh"]):
            raise ValidationError(
                f"contracted capacity {contracted_capacity_wh} Wh exceeds the"
                f" current capacity {unit['current_capacity_wh']} Wh of unit {unit_code}",
                code="capacity_above_current",
            )
        return entity.create_row(
            store,
            actor,
            table="ldes_contracts",
            label="ldes contract",
            values={
                "code": code,
                "unit_id": unit["id"],
                "counterparty": counterparty,
                "contracted_power_w": contracted_power_w,
                "contracted_capacity_wh": contracted_capacity_wh,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "monthly_fee_cents": monthly_fee_cents,
                "availability_target_bp": availability_target_bp,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="ldescontract.add",
            entity="ldes_contract",
            detail=f"{counterparty} {contracted_power_w} W on {unit_code}",
            present_row=lambda s, c: get_contract(s, c),
        )


def _check_not_overcommitted(store: Store, row: Row) -> None:
    unit = unit_row(store, str(row["unit_code"]))
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(contracted_power_w), 0) AS power_w,"
            " COALESCE(SUM(contracted_capacity_wh), 0) AS capacity_wh"
            " FROM ldes_contracts WHERE unit_id = ? AND status = 'active' AND id != ?",
            (unit["id"], row["id"]),
        )
    )
    if int(totals["power_w"]) + int(row["contracted_power_w"]) > int(unit["discharge_power_w"]):
        raise ConflictError(
            f"activating {row['code']} would contract"
            f" {int(totals['power_w']) + int(row['contracted_power_w'])} W against"
            f" the {unit['discharge_power_w']} W discharge rating of {row['unit_code']}",
            code="contract_overcommitted",
        )
    if int(totals["capacity_wh"]) + int(row["contracted_capacity_wh"]) > int(
        unit["current_capacity_wh"]
    ):
        raise ConflictError(
            f"activating {row['code']} would contract"
            f" {int(totals['capacity_wh']) + int(row['contracted_capacity_wh'])} Wh against"
            f" the {unit['current_capacity_wh']} Wh current capacity of {row['unit_code']}",
            code="contract_overcommitted",
        )
