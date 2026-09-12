"""Reservoir monitoring: pressure/temperature readings, brine chemistry.

Split from ``geo_monitoring`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``geo_monitoring``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, geothermal, sqlident, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import ratio_bp, require_non_negative, require_positive

READING_STATUSES = entity.RECORDED_VERIFIED_STATUSES
SAMPLE_STATUSES = entity.RECORDED_VERIFIED_STATUSES
_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
_MEASURABLE = ("completed", "active", "shut_in", "workover")


def _well_select(table: str) -> str:
    return sqlident.joined_select_sql(
        table,
        ("geo_reservoir_readings", "geo_brine_samples"),
        "geo_wells.code AS well_code,"
        " geo_wells.well_kind AS well_kind,"
        " geo_wells.max_flow_milli_kg_s AS well_max_flow,"
        " geo_wells.design_temp_milli_c AS well_design_temp,"
        " geo_plants.code AS plant_code,"
        " geo_plants.min_pressure_milli_bar AS plant_min_pressure,"
        " geo_plants.max_silica_milli_mg_l AS plant_max_silica,"
        " geo_plants.scaling_limit_milli AS plant_scaling_limit,"
        " sites.code AS site_code",
        " JOIN geo_wells ON geo_wells.id = {table}.well_id"
        " JOIN geo_plants ON geo_plants.id = geo_wells.plant_id"
        " JOIN sites ON sites.id = geo_plants.site_id",
    )


def _require_measurable_well(store: Store, code: str) -> Row:
    well = geothermal.well_row(store, code)
    if well["status"] not in _MEASURABLE:
        raise errors.ConflictError(
            f"well {code} is {well['status']}; monitoring needs a completed well",
            code="well_not_completed",
        )
    geothermal.require_live_plant(store, str(well["plant_code"]))
    return well


_READING_SPEC: entity.Spec = (
    "code",
    ("well", "well_code"),
    ("plant", "plant_code"),
    ("site", "site_code"),
    "read_at",
    "pressure_milli_bar",
    entity.milli_field("pressure_bar", "pressure_milli_bar"),
    "temp_milli_c",
    entity.milli_field("temp_c", "temp_milli_c"),
    "flow_milli_kg_s",
    entity.milli_field("flow_kg_s", "flow_milli_kg_s"),
    "enthalpy_milli_kj_kg",
    entity.milli_field("enthalpy_kj_kg", "enthalpy_milli_kj_kg"),
    "status",
    "created_by",
    "verified_by",
    "verified_at",
    *entity.SPEC_TAIL,
)
reading_row = entity.row_lookup(
    _well_select("geo_reservoir_readings"), "geo_reservoir_readings", "reservoir reading"
)


def present_reading(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _READING_SPEC)
    presented["below_min_pressure"] = int(row["pressure_milli_bar"]) < int(
        row["plant_min_pressure"]
    )
    presented["pressure_margin_milli_bar"] = int(row["pressure_milli_bar"]) - int(
        row["plant_min_pressure"]
    )
    presented["temp_vs_design_bp"] = ratio_bp(
        int(row["temp_milli_c"]), int(row["well_design_temp"])
    )
    presented["flow_utilisation_bp"] = (
        ratio_bp(int(row["flow_milli_kg_s"]), int(row["well_max_flow"]))
        if int(row["well_max_flow"]) > 0
        else None
    )
    return presented


get_reading = entity.derived_presenter(reading_row, present_reading)
list_readings = entity.presenting_lister(
    "list_readings",
    _well_select("geo_reservoir_readings"),
    _READING_SPEC,
    "geo_reservoir_readings.read_at, geo_reservoir_readings.code",
    (
        ("well_code", "geo_wells.code", validate.optional_code),
        ("plant_code", "geo_plants.code", validate.optional_code),
        (
            "status",
            "geo_reservoir_readings.status",
            validate.choice_filter(READING_STATUSES, "status"),
        ),
    ),
    get_reading,
)


def add_reading(
    store: Store,
    actor: str,
    *,
    code: str,
    well_code: str,
    read_at: str,
    pressure_milli_bar: int,
    temp_milli_c: int,
    flow_milli_kg_s: int,
    enthalpy_milli_kj_kg: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    stamp = format_instant(parse_instant(read_at, "read_at"))
    require_positive(pressure_milli_bar, "pressure_bar")
    if not 0 <= temp_milli_c <= 400_000:
        raise errors.ValidationError("temp_c must be between 0 and 400", code="temp_out_of_range")
    require_non_negative(flow_milli_kg_s, "flow_kg_s")
    require_positive(enthalpy_milli_kj_kg, "enthalpy_kj_kg")
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = _require_measurable_well(store, well_code)
        if well["well_kind"] == "monitoring" and flow_milli_kg_s != 0:
            raise errors.ValidationError(
                "a monitoring well does not flow; flow must be 0", code="monitoring_flow"
            )
        if flow_milli_kg_s > int(well["max_flow_milli_kg_s"]):
            raise errors.ValidationError(
                f"flow exceeds well {well_code} maximum flow", code="flow_exceeds_max"
            )
        clash = store.fetch_one(
            "SELECT code FROM geo_reservoir_readings WHERE well_id = ?"
            " AND read_at = ? AND status != 'void' LIMIT 1",
            (well["id"], stamp),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"well {well_code} already has reading {clash['code']} at {stamp}",
                code="reading_duplicate_instant",
            )
        return entity.create_row(
            store,
            actor,
            table="geo_reservoir_readings",
            label="reservoir reading",
            values={
                "code": code,
                "well_id": well["id"],
                "read_at": stamp,
                "pressure_milli_bar": pressure_milli_bar,
                "temp_milli_c": temp_milli_c,
                "flow_milli_kg_s": flow_milli_kg_s,
                "enthalpy_milli_kj_kg": enthalpy_milli_kj_kg,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_at": None,
                "note": note,
            },
            audit_action="georeading.add",
            entity="geo_reservoir_reading",
            detail=f"{well_code} at {stamp}",
            present_row=lambda s, c: get_reading(s, c),
        )
