"""Measured savings (M&V) and energy-performance contracts.

Split from ``retrofit_mv`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``retrofit_mv``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import (
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
)
from solvara.render import Payload
from solvara.retrofit_buildings import require_live_building
from solvara.retrofit_packages import package_row, package_totals
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import (
    format_kwh,
    half_up_div,
    ratio_bp,
    require_non_negative,
    require_positive,
)

MV_METHODS = (
    "ipmvp_option_a",
    "ipmvp_option_b",
    "ipmvp_option_c",
    "ipmvp_option_d",
    "deemed",
    "metered",
)
MV_STATUSES = entity.RECORDED_VERIFIED_STATUSES
MV_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
EPC_STATUSES = DRAFT_STATUSES
EPC_TRANSITIONS = DRAFT_LIFECYCLE

_MV_SELECT = (
    "SELECT retrofit_mv_records.*, retrofit_buildings.code AS building_code,"
    " retrofit_packages.code AS package_code FROM retrofit_mv_records"
    " JOIN retrofit_buildings"
    "   ON retrofit_buildings.id = retrofit_mv_records.building_id"
    " LEFT JOIN retrofit_packages"
    "   ON retrofit_packages.id = retrofit_mv_records.package_id"
)
_MV_SPEC: entity.Spec = (
    "code",
    ("building", "building_code"),
    ("package", "package_code"),
    "method",
    "period_start",
    "period_end",
    "baseline_wh",
    entity.kwh_field("baseline_kwh", "baseline_wh"),
    "actual_wh",
    entity.kwh_field("actual_kwh", "actual_wh"),
    "adjustment_wh",
    "status",
    "verified_by",
    "verified_on",
    "created_by",
    *entity.SPEC_TAIL,
)
mv_row = entity.row_lookup(_MV_SELECT, "retrofit_mv_records", "M&V record")


def period_days(row: Row) -> int:
    start = parse_day(str(row["period_start"]), "period_start")
    end = parse_day(str(row["period_end"]), "period_end")
    return (end - start).days


def saving_wh(row: Row) -> int:
    """Derived saving; negative stays negative, never clamped."""
    return int(row["baseline_wh"]) + int(row["adjustment_wh"]) - int(row["actual_wh"])


def present_mv(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MV_SPEC)
    saving = saving_wh(row)
    presented["saving_wh"] = saving
    presented["saving_kwh"] = format_kwh(saving)
    presented["saving_bp"] = ratio_bp(saving, int(row["baseline_wh"]))
    presented["period_days"] = period_days(row)
    presented["annualised_saving_wh"] = half_up_div(saving * 365, presented["period_days"])
    presented["negative_saving"] = saving < 0
    presented["expected_saving_wh"] = None
    presented["realisation_bp"] = None
    if row["package_id"] is not None:
        totals = package_totals(store, int(row["package_id"]))
        expected = half_up_div(int(totals["est_annual_saving_wh"]) * presented["period_days"], 365)
        presented["expected_saving_wh"] = expected
        presented["realisation_bp"] = ratio_bp(saving, expected)
    return presented


get_mv = entity.derived_presenter(mv_row, present_mv)
list_mv = entity.presenting_lister(
    "list_mv",
    _MV_SELECT,
    _MV_SPEC,
    "retrofit_mv_records.period_start, retrofit_mv_records.code",
    (
        ("building_code", "retrofit_buildings.code", validate.optional_code),
        ("package_code", "retrofit_packages.code", validate.optional_code),
        ("status", "retrofit_mv_records.status", validate.choice_filter(MV_STATUSES, "status")),
        ("method", "retrofit_mv_records.method", validate.choice_filter(MV_METHODS, "method")),
    ),
    get_mv,
)


def add_mv(
    store: Store,
    actor: str,
    *,
    code: str,
    building_code: str,
    package_code: str | None = None,
    method: str,
    period_start: str,
    period_end: str,
    baseline_wh: int,
    actual_wh: int,
    adjustment_wh: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, MV_METHODS, "method")
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    if end <= start:
        raise errors.ValidationError(
            f"period_end {end} must follow period_start {start}",
            code="window_inverted",
        )
    require_positive(baseline_wh, "baseline")
    require_non_negative(actual_wh, "actual")
    if baseline_wh + adjustment_wh < 0:
        raise errors.ValidationError(
            "adjustment drives the adjusted baseline below zero",
            code="adjustment_below_baseline",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        building = require_live_building(store, building_code)
        package_id: int | None = None
        if package_code is not None:
            package = package_row(store, package_code)
            if int(package["building_id"]) != int(building["id"]):
                raise errors.ValidationError(
                    f"package {package_code} belongs to building"
                    f" {package['building_code']}, not {building_code}",
                    code="package_building_mismatch",
                )
            if package["status"] != "completed":
                raise errors.ConflictError(
                    f"package {package_code} is {package['status']};"
                    " M&V measures a completed package",
                    code="package_not_completed",
                )
            package_id = int(package["id"])
        return entity.create_row(
            store,
            actor,
            table="retrofit_mv_records",
            label="M&V record",
            values={
                "code": code,
                "building_id": building["id"],
                "package_id": package_id,
                "method": method,
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "baseline_wh": baseline_wh,
                "actual_wh": actual_wh,
                "adjustment_wh": adjustment_wh,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="rbmv.add",
            entity="retrofit_mv_record",
            detail=f"{method} M&V for {building_code}",
            present_row=lambda s, c: get_mv(s, c),
        )
