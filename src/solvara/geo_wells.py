"""Geothermal wells: production, injection and monitoring.

Split from ``geothermal`` (plants) at the well seam: only
production and injection wells flow, completion is a second-person
decision, and the active flow capacity of either kind may not
exceed the plant design flow. Workover is entered and left only
through a workover record.
Split from ``geothermal`` (plants and their design promises) at the
well seam: a well flows only within its plant's design flow, workover
is entered and left only through a workover record, and completion is
signed off second-person. Re-exported from ``geothermal``.
"""

from __future__ import annotations

from solvara import entity, errors, geothermal, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_milliunits, ratio_bp, require_positive

WELL_KINDS = ("production", "injection", "monitoring")
WELL_STATUSES = (
    "planned",
    "drilling",
    "completed",
    "active",
    "shut_in",
    "workover",
    "abandoned",
)
# Workover is entered and left only through a workover record, so
# the well can never claim to be under intervention without one.
WELL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("drilling", "abandoned"),
    "drilling": ("completed", "abandoned"),
    "completed": ("active", "shut_in", "abandoned"),
    "active": ("shut_in",),
    "shut_in": ("active", "abandoned"),
    "workover": (),
    "abandoned": (),
}
READY_WELL_STATUSES = ("completed", "active", "shut_in")

_WELL_SELECT = (
    "SELECT geo_wells.*, geo_plants.code AS plant_code,"
    " geo_plants.status AS plant_status, sites.code AS site_code"
    " FROM geo_wells JOIN geo_plants ON geo_plants.id = geo_wells.plant_id"
    " JOIN sites ON sites.id = geo_plants.site_id"
)
_WELL_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "well_kind",
    "status",
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "max_flow_milli_kg_s",
    entity.milli_field("max_flow_kg_s", "max_flow_milli_kg_s"),
    "design_temp_milli_c",
    entity.milli_field("design_temp_c", "design_temp_milli_c"),
    "drilled_on",
    "completed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
well_row = entity.row_lookup(_WELL_SELECT, "geo_wells", "geothermal well")


def present_well(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WELL_SPEC)
    latest = store.fetch_one(
        "SELECT pressure_milli_bar, temp_milli_c, flow_milli_kg_s, read_at"
        " FROM geo_reservoir_readings WHERE well_id = ? AND status = 'verified'"
        " ORDER BY read_at DESC, id DESC LIMIT 1",
        (row["id"],),
    )
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM geo_reservoir_readings WHERE well_id = ?"
            "   AND status = 'verified') AS readings,"
            " (SELECT COUNT(*) FROM geo_brine_samples WHERE well_id = ?"
            "   AND status = 'verified') AS samples,"
            " (SELECT code FROM geo_workovers WHERE well_id = ?"
            "   AND status IN ('planned','approved','in_progress')"
            "   ORDER BY scheduled_on, code LIMIT 1) AS open_workover",
            (row["id"],) * 3,
        )
    )
    presented["verified_reading_count"] = int(totals["readings"])
    presented["verified_sample_count"] = int(totals["samples"])
    presented["open_workover"] = totals["open_workover"]
    presented["latest_read_at"] = latest["read_at"] if latest else None
    presented["latest_pressure_milli_bar"] = int(latest["pressure_milli_bar"]) if latest else None
    presented["latest_temp_milli_c"] = int(latest["temp_milli_c"]) if latest else None
    presented["latest_flow_milli_kg_s"] = int(latest["flow_milli_kg_s"]) if latest else None
    if latest and int(row["max_flow_milli_kg_s"]) > 0:
        presented["flow_utilisation_bp"] = ratio_bp(
            int(latest["flow_milli_kg_s"]), int(row["max_flow_milli_kg_s"])
        )
    else:
        presented["flow_utilisation_bp"] = None
    return presented


get_well = entity.derived_presenter(well_row, present_well)
list_wells = entity.presenting_lister(
    "list_wells",
    _WELL_SELECT,
    _WELL_SPEC,
    "geo_wells.code",
    (
        ("plant_code", "geo_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "geo_wells.status", validate.choice_filter(WELL_STATUSES, "status")),
        ("well_kind", "geo_wells.well_kind", validate.choice_filter(WELL_KINDS, "well_kind")),
    ),
    get_well,
)


def add_well(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    well_kind: str,
    depth_milli_m: int,
    max_flow_milli_kg_s: int,
    design_temp_milli_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    well_kind = validate.require_choice(well_kind, WELL_KINDS, "well_kind")
    require_positive(depth_milli_m, "depth_m")
    if well_kind == "monitoring" and max_flow_milli_kg_s != 0:
        raise errors.ValidationError(
            "a monitoring well does not flow; max_flow must be 0",
            code="monitoring_flow",
        )
    if well_kind != "monitoring":
        require_positive(max_flow_milli_kg_s, "max_flow_kg_s")
    if not 0 <= design_temp_milli_c <= 400_000:
        raise errors.ValidationError(
            "design_temp_c must be between 0 and 400", code="temp_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = geothermal.require_live_plant(store, plant_code)
        if max_flow_milli_kg_s > int(plant["design_flow_milli_kg_s"]):
            raise errors.ValidationError(
                f"well max flow {format_milliunits(max_flow_milli_kg_s)} kg/s exceeds"
                f" plant design flow"
                f" {format_milliunits(int(plant['design_flow_milli_kg_s']))} kg/s",
                code="well_exceeds_design_flow",
            )
        return entity.create_row(
            store,
            actor,
            table="geo_wells",
            label="geothermal well",
            values={
                "code": code,
                "plant_id": plant["id"],
                "well_kind": well_kind,
                "status": "planned",
                "depth_milli_m": depth_milli_m,
                "max_flow_milli_kg_s": max_flow_milli_kg_s,
                "design_temp_milli_c": design_temp_milli_c,
                "drilled_on": None,
                "completed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="geowell.add",
            entity="geo_well",
            detail=f"{well_kind} well on {plant_code}",
            present_row=lambda s, c: get_well(s, c),
        )


def set_well_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, WELL_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = well_row(store, code)
        entity.check_transition(
            "geothermal well", code, str(row["status"]), target, WELL_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "drilling":
            extra = {"drilled_on": day}
        elif target == "completed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"well {code} was registered by {actor};"
                " a second person must sign off completion",
            )
            if row["drilled_on"] and day < str(row["drilled_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes drilled_on {row['drilled_on']}",
                    code="completed_before_drilled",
                )
            extra = {"completed_on": day}
        elif target == "active":
            plant = geothermal.require_active_plant(store, str(row["plant_code"]))
            if row["well_kind"] != "monitoring":
                others = entity.require_written(
                    store.fetch_one(
                        "SELECT COALESCE(SUM(max_flow_milli_kg_s), 0) AS flow"
                        " FROM geo_wells WHERE plant_id = ? AND well_kind = ?"
                        " AND status = 'active' AND id != ?",
                        (plant["id"], row["well_kind"], row["id"]),
                    )
                )
                if int(others["flow"]) + int(row["max_flow_milli_kg_s"]) > int(
                    plant["design_flow_milli_kg_s"]
                ):
                    raise errors.ConflictError(
                        f"active {row['well_kind']} flow would exceed plant"
                        f" {row['plant_code']} design flow",
                        code="design_flow_exceeded",
                    )
        elif target == "abandoned":
            open_wo = store.fetch_one(
                "SELECT code FROM geo_workovers WHERE well_id = ?"
                " AND status IN ('planned','approved','in_progress') LIMIT 1",
                (row["id"],),
            )
            if open_wo is not None:
                raise errors.ConflictError(
                    f"well {code} still has open workover {open_wo['code']}",
                    code="well_workover_open",
                )
        entity.apply_status_change(
            store,
            actor,
            table="geo_wells",
            label="geothermal well",
            row=row,
            target=target,
            transitions=WELL_TRANSITIONS,
            audit_action="geowell.status",
            entity="geo_well",
            extra=extra,
        )
        return get_well(store, code)
