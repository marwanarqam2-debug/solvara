"""Reservoir monitoring: pressure/temperature readings, brine chemistry.

Readings are recorded then verified by a second person; only
verified readings feed decline reporting, so an unverified gauge
value can never move the reservoir story. Brine samples carry the
chemistry that drives scaling — pH, silica, chloride, total
dissolved solids and the calcite scaling index — judged against
the plant's own silica and scaling limits at presentation time,
never against thresholds restated here.
"""

from __future__ import annotations

from solvara import entity, errors, geothermal, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_stamp, parse_day, parse_instant
from solvara.units import ratio_bp, require_non_negative, require_positive

READING_STATUSES = ("recorded", "verified", "void")
SAMPLE_STATUSES = ("recorded", "verified", "void")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
_MEASURABLE = ("completed", "active", "shut_in", "workover")


def _well_select(table: str) -> str:
    if table not in ("geo_reservoir_readings", "geo_brine_samples"):
        raise ValueError(f"unknown monitoring table: {table}")
    return (  # noqa: S608 - table is allowlisted above, values are bound
        f"SELECT {table}.*, geo_wells.code AS well_code,"
        " geo_wells.well_kind AS well_kind,"
        " geo_wells.max_flow_milli_kg_s AS well_max_flow,"
        " geo_wells.design_temp_milli_c AS well_design_temp,"
        " geo_plants.code AS plant_code,"
        " geo_plants.min_pressure_milli_bar AS plant_min_pressure,"
        " geo_plants.max_silica_milli_mg_l AS plant_max_silica,"
        " geo_plants.scaling_limit_milli AS plant_scaling_limit,"
        f" sites.code AS site_code FROM {table}"
        f" JOIN geo_wells ON geo_wells.id = {table}.well_id"
        " JOIN geo_plants ON geo_plants.id = geo_wells.plant_id"
        " JOIN sites ON sites.id = geo_plants.site_id"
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


def set_reading_status(
    store: Store, actor: str, code: str, status: str, *, at: str | None = None
) -> Payload:
    target = validate.require_choice(status, READING_STATUSES, "status")
    stamp = format_instant(parse_instant(at, "at")) if at else now_stamp()
    with store.transaction():
        row = reading_row(store, code)
        entity.check_transition("reservoir reading", code, str(row["status"]), target, _TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"reading {code} was recorded by {actor};" " a second person must verify it",
            )
            if stamp < str(row["read_at"]):
                raise errors.ValidationError(
                    f"verified_at {stamp} precedes read_at {row['read_at']}",
                    code="verified_before_read",
                )
            extra = {"verified_by": actor, "verified_at": stamp}
        entity.apply_status_change(
            store,
            actor,
            table="geo_reservoir_readings",
            label="reservoir reading",
            row=row,
            target=target,
            transitions=_TRANSITIONS,
            audit_action="georeading.status",
            entity="geo_reservoir_reading",
            extra=extra,
        )
        return get_reading(store, code)


_SAMPLE_SPEC: entity.Spec = (
    "code",
    ("well", "well_code"),
    ("plant", "plant_code"),
    ("site", "site_code"),
    "sampled_on",
    "ph_milli",
    entity.milli_field("ph", "ph_milli"),
    "silica_milli_mg_l",
    entity.milli_field("silica_mg_l", "silica_milli_mg_l"),
    "chloride_milli_mg_l",
    entity.milli_field("chloride_mg_l", "chloride_milli_mg_l"),
    "tds_milli_mg_l",
    entity.milli_field("tds_mg_l", "tds_milli_mg_l"),
    "scaling_index_milli",
    entity.milli_field("scaling_index", "scaling_index_milli"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
sample_row = entity.row_lookup(
    _well_select("geo_brine_samples"), "geo_brine_samples", "brine sample"
)


def scaling_risk(row: Row) -> str:
    """Risk band against the plant limits carried on the joined row."""
    if int(row["scaling_index_milli"]) > int(row["plant_scaling_limit"]) or int(
        row["silica_milli_mg_l"]
    ) > int(row["plant_max_silica"]):
        return "high"
    silica_share = ratio_bp(int(row["silica_milli_mg_l"]), int(row["plant_max_silica"]))
    if int(row["scaling_index_milli"]) > int(row["plant_scaling_limit"]) - 500 or (
        silica_share is not None and silica_share > 8000
    ):
        return "moderate"
    return "low"


def present_sample(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SAMPLE_SPEC)
    presented["scaling_exceeds_limit"] = int(row["scaling_index_milli"]) > int(
        row["plant_scaling_limit"]
    )
    presented["silica_exceeds_limit"] = int(row["silica_milli_mg_l"]) > int(row["plant_max_silica"])
    presented["silica_share_bp"] = ratio_bp(
        int(row["silica_milli_mg_l"]), int(row["plant_max_silica"])
    )
    presented["scaling_risk"] = scaling_risk(row)
    return presented


get_sample = entity.derived_presenter(sample_row, present_sample)
list_samples = entity.presenting_lister(
    "list_samples",
    _well_select("geo_brine_samples"),
    _SAMPLE_SPEC,
    "geo_brine_samples.sampled_on, geo_brine_samples.code",
    (
        ("well_code", "geo_wells.code", validate.optional_code),
        ("plant_code", "geo_plants.code", validate.optional_code),
        ("status", "geo_brine_samples.status", validate.choice_filter(SAMPLE_STATUSES, "status")),
    ),
    get_sample,
)


def add_sample(
    store: Store,
    actor: str,
    *,
    code: str,
    well_code: str,
    sampled_on: str,
    ph_milli: int,
    silica_milli_mg_l: int,
    chloride_milli_mg_l: int,
    tds_milli_mg_l: int,
    scaling_index_milli: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(sampled_on, "sampled_on").isoformat()
    if not 0 <= ph_milli <= 14_000:
        raise errors.ValidationError("ph must be between 0 and 14", code="ph_out_of_range")
    require_non_negative(silica_milli_mg_l, "silica_mg_l")
    require_non_negative(chloride_milli_mg_l, "chloride_mg_l")
    require_non_negative(tds_milli_mg_l, "tds_mg_l")
    if tds_milli_mg_l < silica_milli_mg_l + chloride_milli_mg_l:
        raise errors.ValidationError(
            "tds cannot be less than silica plus chloride", code="tds_below_components"
        )
    if not -5000 <= scaling_index_milli <= 5000:
        raise errors.ValidationError(
            "scaling_index must be between -5 and 5", code="scaling_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = _require_measurable_well(store, well_code)
        if well["well_kind"] == "monitoring":
            raise errors.ConflictError(
                f"well {well_code} is a monitoring well; brine is sampled"
                " from production or injection wells",
                code="brine_on_monitoring_well",
            )
        return entity.create_row(
            store,
            actor,
            table="geo_brine_samples",
            label="brine sample",
            values={
                "code": code,
                "well_id": well["id"],
                "sampled_on": day,
                "ph_milli": ph_milli,
                "silica_milli_mg_l": silica_milli_mg_l,
                "chloride_milli_mg_l": chloride_milli_mg_l,
                "tds_milli_mg_l": tds_milli_mg_l,
                "scaling_index_milli": scaling_index_milli,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="geobrine.add",
            entity="geo_brine_sample",
            detail=f"{well_code} sampled {day}",
            present_row=lambda s, c: get_sample(s, c),
        )


def set_sample_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SAMPLE_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_stamp()[:10]
    with store.transaction():
        row = sample_row(store, code)
        entity.check_transition("brine sample", code, str(row["status"]), target, _TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"brine sample {code} was recorded by {actor};" " a second person must verify it",
            )
            if day < str(row["sampled_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes sampled_on {row['sampled_on']}",
                    code="verified_before_sampled",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="geo_brine_samples",
            label="brine sample",
            row=row,
            target=target,
            transitions=_TRANSITIONS,
            audit_action="geobrine.status",
            entity="geo_brine_sample",
            extra=extra,
        )
        return get_sample(store, code)
