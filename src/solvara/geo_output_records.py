"""Geothermal output and heat sales.

Split from ``geo_output`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``geo_output``, which
import surface.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, errors, geothermal, validate
from solvara.entity_lifecycle import (
    CONFIRMED_SETTLED_LIFECYCLE,
    CONFIRMED_SETTLED_STATUSES,
    CONFIRMED_VOID_LIFECYCLE,
    CONFIRMED_VOID_STATUSES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative

OUTPUT_STATUSES = CONFIRMED_VOID_STATUSES
SALE_STATUSES = CONFIRMED_SETTLED_STATUSES
_OUTPUT_TRANSITIONS = CONFIRMED_VOID_LIFECYCLE
_SALE_TRANSITIONS = CONFIRMED_SETTLED_LIFECYCLE

_OUTPUT_SELECT = (
    "SELECT geo_output_records.*, geo_plants.code AS plant_code,"
    " geo_plants.rated_power_w AS plant_rated_w,"
    " geo_plants.thermal_capacity_w AS plant_thermal_w,"
    " sites.code AS site_code FROM geo_output_records"
    " JOIN geo_plants ON geo_plants.id = geo_output_records.plant_id"
    " JOIN sites ON sites.id = geo_plants.site_id"
)
_OUTPUT_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "period_start",
    "period_end",
    "electric_wh",
    entity.kwh_field("electric_kwh", "electric_wh"),
    "heat_wh",
    entity.kwh_field("heat_kwh", "heat_wh"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
output_row = entity.row_lookup(_OUTPUT_SELECT, "geo_output_records", "geothermal output")


def _period_hours(row: Row) -> int:
    start = date.fromisoformat(str(row["period_start"]))
    end = date.fromisoformat(str(row["period_end"]))
    return (end - start).days * 24


def present_output(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _OUTPUT_SPEC)
    hours = _period_hours(row)
    presented["period_hours"] = hours
    presented["capacity_factor_bp"] = ratio_bp(
        int(row["electric_wh"]), int(row["plant_rated_w"]) * hours
    )
    presented["thermal_factor_bp"] = ratio_bp(
        int(row["heat_wh"]), int(row["plant_thermal_w"]) * hours
    )
    sold = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(heat_wh), 0) AS sold,"
            " COALESCE(SUM(amount_cents), 0) AS amount FROM geo_heat_sales"
            " WHERE output_id = ? AND status != 'void'",
            (row["id"],),
        )
    )
    presented["heat_sold_wh"] = int(sold["sold"])
    presented["heat_unsold_wh"] = int(row["heat_wh"]) - int(sold["sold"])
    presented["heat_sold_cents"] = int(sold["amount"])
    return presented


get_output = entity.derived_presenter(output_row, present_output)
list_outputs = entity.presenting_lister(
    "list_outputs",
    _OUTPUT_SELECT,
    _OUTPUT_SPEC,
    "geo_output_records.period_start, geo_output_records.code",
    (
        ("plant_code", "geo_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "geo_output_records.status",
            validate.choice_filter(OUTPUT_STATUSES, "status"),
        ),
    ),
    get_output,
)


def add_output(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    period_start: str,
    period_end: str,
    electric_wh: int,
    heat_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    if end <= start:
        raise errors.ValidationError(
            f"period_end {end} must be after period_start {start}", code="bad_period"
        )
    require_non_negative(electric_wh, "electric_kwh")
    require_non_negative(heat_wh, "heat_kwh")
    if electric_wh + heat_wh == 0:
        raise errors.ValidationError(
            "an output period with no generation records nothing", code="zero_output"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = geothermal.require_active_plant(store, plant_code)
        hours = (end - start).days * 24
        if electric_wh > int(plant["rated_power_w"]) * hours:
            raise errors.ValidationError(
                "electric output exceeds rated power over the period",
                code="output_exceeds_rated",
            )
        if heat_wh > int(plant["thermal_capacity_w"]) * hours:
            raise errors.ValidationError(
                "heat output exceeds thermal capacity over the period",
                code="heat_exceeds_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM geo_output_records WHERE plant_id = ?"
            " AND status != 'void' AND period_start < ? AND ? < period_end"
            " ORDER BY code LIMIT 1",
            (plant["id"], end.isoformat(), start.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"output period overlaps record {clash['code']} on plant {plant_code}",
                code="output_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="geo_output_records",
            label="geothermal output",
            values={
                "code": code,
                "plant_id": plant["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "electric_wh": electric_wh,
                "heat_wh": heat_wh,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="geooutput.add",
            entity="geo_output_record",
            detail=f"{start}..{end} on {plant_code}",
            present_row=lambda s, c: get_output(s, c),
        )
