"""Reinjection compliance and well workovers.

Split from ``geo_ops`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``geo_ops``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, geothermal, validate
from solvara.entity_lifecycle import (
    CONFIRMED_VOID_LIFECYCLE,
    CONFIRMED_VOID_STATUSES,
    PLANNED_WORK_LIFECYCLE,
    PLANNED_WORK_STATUSES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

REINJECTION_STATUSES = CONFIRMED_VOID_STATUSES
WORKOVER_KINDS = (
    "scale_removal",
    "pump_replacement",
    "casing_repair",
    "stimulation",
    "inspection",
    "other",
)
WORKOVER_STATUSES = PLANNED_WORK_STATUSES
_REINJECTION_TRANSITIONS = CONFIRMED_VOID_LIFECYCLE
_WORKOVER_TRANSITIONS = PLANNED_WORK_LIFECYCLE
OPEN_WORKOVER_STATUSES = ("planned", "approved", "in_progress")

_REINJECTION_SELECT = (
    "SELECT geo_reinjection_records.*, geo_plants.code AS plant_code,"
    " geo_plants.reinjection_target_bp AS plant_target_bp,"
    " sites.code AS site_code FROM geo_reinjection_records"
    " JOIN geo_plants ON geo_plants.id = geo_reinjection_records.plant_id"
    " JOIN sites ON sites.id = geo_plants.site_id"
)
_REINJECTION_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "period_start",
    "period_end",
    "produced_kg",
    "reinjected_kg",
    "vented_kg",
    "status",
    "waiver_reason",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
reinjection_row = entity.row_lookup(
    _REINJECTION_SELECT, "geo_reinjection_records", "reinjection record"
)


def present_reinjection(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _REINJECTION_SPEC)
    compliance = ratio_bp(int(row["reinjected_kg"]), int(row["produced_kg"]))
    presented["compliance_bp"] = compliance
    presented["target_bp"] = int(row["plant_target_bp"])
    presented["meets_target"] = compliance is not None and compliance >= int(row["plant_target_bp"])
    presented["shortfall_kg"] = max(
        0,
        (int(row["produced_kg"]) * int(row["plant_target_bp"]) + 9999) // 10000
        - int(row["reinjected_kg"]),
    )
    presented["unaccounted_kg"] = (
        int(row["produced_kg"]) - int(row["reinjected_kg"]) - int(row["vented_kg"])
    )
    return presented


get_reinjection = entity.derived_presenter(reinjection_row, present_reinjection)
list_reinjection = entity.presenting_lister(
    "list_reinjection",
    _REINJECTION_SELECT,
    _REINJECTION_SPEC,
    "geo_reinjection_records.period_start, geo_reinjection_records.code",
    (
        ("plant_code", "geo_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "geo_reinjection_records.status",
            validate.choice_filter(REINJECTION_STATUSES, "status"),
        ),
    ),
    get_reinjection,
)


def add_reinjection(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    period_start: str,
    period_end: str,
    produced_kg: int,
    reinjected_kg: int,
    vented_kg: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    if end <= start:
        raise errors.ValidationError(
            f"period_end {end} must be after period_start {start}", code="bad_period"
        )
    require_positive(produced_kg, "produced_kg")
    require_non_negative(reinjected_kg, "reinjected_kg")
    require_non_negative(vented_kg, "vented_kg")
    if reinjected_kg + vented_kg > produced_kg:
        raise errors.ValidationError(
            "reinjected plus vented cannot exceed produced brine",
            code="mass_balance_exceeded",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = geothermal.require_live_plant(store, plant_code)
        clash = store.fetch_one(
            "SELECT code FROM geo_reinjection_records WHERE plant_id = ?"
            " AND status != 'void' AND period_start < ? AND ? < period_end"
            " ORDER BY code LIMIT 1",
            (plant["id"], end.isoformat(), start.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"reinjection period overlaps record {clash['code']} on plant {plant_code}",
                code="reinjection_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="geo_reinjection_records",
            label="reinjection record",
            values={
                "code": code,
                "plant_id": plant["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "produced_kg": produced_kg,
                "reinjected_kg": reinjected_kg,
                "vented_kg": vented_kg,
                "status": "draft",
                "waiver_reason": "",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="georeinject.add",
            entity="geo_reinjection_record",
            detail=f"{start}..{end} on {plant_code}",
            present_row=lambda s, c: get_reinjection(s, c),
        )
