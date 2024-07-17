"""Floating arrays, their moorings/anchors and float inverters.

An array's rated power is derived from module count and module
rating, never stored, so the headline cannot disagree with the
register. Footprints sum against the reservoir coverage cap at
registration and are refused whole past it. An array activates
only on an active reservoir with at least one active mooring
holding it; moorings register on a planned array so that order is
possible, and anchor lines shorter than the water is deep are
refused. Inverter capacity on floats may not exceed the array's
DC rating in total.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.fpv_reservoirs import coverage_limit_m2, require_live_reservoir
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kw, ratio_bp, require_positive

ARRAY_STATUSES = ("planned", "active", "maintenance", "retired")
ARRAY_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE
MOORING_KINDS = ("anchor_line", "elastic_line", "pile", "shore_line")
ANCHOR_TYPES = ("deadweight", "screw", "drag_embedment", "pile", "shore")
INVERTER_PLATFORMS = ("central_float", "string_float", "shore")

_ARRAY_SELECT = (
    "SELECT fpv_arrays.*, fpv_reservoirs.code AS reservoir_code,"
    " fpv_reservoirs.status AS reservoir_status,"
    " fpv_reservoirs.surface_area_m2 AS surface_area_m2,"
    " fpv_reservoirs.max_coverage_bp AS max_coverage_bp,"
    " fpv_reservoirs.max_depth_milli_m AS max_depth_milli_m"
    " FROM fpv_arrays"
    " JOIN fpv_reservoirs ON fpv_reservoirs.id = fpv_arrays.reservoir_id"
)
_ARRAY_SPEC: entity.Spec = (
    "code",
    ("reservoir", "reservoir_code"),
    "name",
    "module_count",
    "module_rated_w",
    "float_count",
    "footprint_m2",
    "tilt_tenths_deg",
    entity.tenths_field("tilt_deg", "tilt_tenths_deg"),
    "azimuth_deg",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
array_row = entity.row_lookup(_ARRAY_SELECT, "fpv_arrays", "floating array")
require_live_array = entity.status_guard(
    array_row,
    "floating array",
    forbidden={"retired": ("array_retired", "is retired")},
)
require_active_array = entity.status_guard(
    array_row,
    "floating array",
    forbidden={"retired": ("array_retired", "is retired")},
    required=("active", "array_not_active", "; this needs an active array"),
)


def array_rated_w(row: Row) -> int:
    return int(row["module_count"]) * int(row["module_rated_w"])


def present_array(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ARRAY_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM fpv_moorings WHERE array_id = ?"
            "   AND status = 'active') AS active_moorings,"
            " (SELECT COALESCE(SUM(rated_load_milli_kn), 0)"
            "   FROM fpv_moorings WHERE array_id = ?"
            "   AND status = 'active') AS mooring_load,"
            " (SELECT COALESCE(SUM(rated_power_w), 0) FROM fpv_inverters"
            "   WHERE array_id = ? AND status = 'active')"
            "   AS inverter_w,"
            " (SELECT COUNT(*) FROM fpv_biofouling WHERE array_id = ?"
            "   AND status != 'closed') AS open_fouling,"
            " (SELECT COUNT(*) FROM fpv_biofouling WHERE array_id = ?"
            "   AND status != 'closed'"
            "   AND severity IN ('major','critical')) AS serious_fouling,"
            " (SELECT COALESCE(SUM(generated_wh), 0) FROM fpv_generation"
            "   WHERE array_id = ?"
            "   AND status IN ('confirmed','locked')) AS generated_wh,"
            " (SELECT COUNT(*) FROM fpv_generation WHERE array_id = ?"
            "   AND status IN ('confirmed','locked')) AS generation_days",
            (row["id"],) * 7,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "active_moorings",
            "open_fouling",
            "serious_fouling",
            "generated_wh",
            "generation_days",
        )
    )
    rated = array_rated_w(row)
    presented["rated_power_w"] = rated
    presented["rated_power_kw"] = format_kw(rated)
    presented["coverage_bp"] = ratio_bp(int(row["footprint_m2"]), int(row["surface_area_m2"]))
    presented["mooring_rated_load_milli_kn"] = int(totals["mooring_load"])
    inverter_w = int(totals["inverter_w"])
    presented["inverter_capacity_w"] = inverter_w
    presented["inverter_cover_bp"] = ratio_bp(inverter_w, rated)
    return presented


get_array = entity.derived_presenter(array_row, present_array)
list_arrays = entity.presenting_lister(
    "list_arrays",
    _ARRAY_SELECT,
    _ARRAY_SPEC,
    "fpv_arrays.code",
    (
        ("reservoir_code", "fpv_reservoirs.code", validate.optional_code),
        ("status", "fpv_arrays.status", validate.choice_filter(ARRAY_STATUSES, "status")),
    ),
    get_array,
)


def add_array(
    store: Store,
    actor: str,
    *,
    code: str,
    reservoir_code: str,
    name: str,
    module_count: int,
    module_rated_w: int,
    float_count: int,
    footprint_m2: int,
    tilt_tenths_deg: int,
    azimuth_deg: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(module_count, "module_count")
    if not 1 <= module_rated_w <= 2000:
        raise errors.ValidationError(
            "module_rated_w must be 1..2000", code="module_power_out_of_range"
        )
    require_positive(float_count, "float_count")
    if float_count > module_count:
        raise errors.ValidationError(
            "float_count exceeds module_count", code="floats_exceed_modules"
        )
    require_positive(footprint_m2, "footprint")
    if not 0 <= tilt_tenths_deg <= 600:
        raise errors.ValidationError(
            "tilt must be between 0 and 60.0 degrees", code="tilt_out_of_range"
        )
    if not 0 <= azimuth_deg <= 359:
        raise errors.ValidationError(
            "azimuth must be 0..359 degrees", code="azimuth_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        reservoir = require_live_reservoir(store, reservoir_code)
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(footprint_m2), 0) AS footprint"
                " FROM fpv_arrays WHERE reservoir_id = ?"
                " AND status != 'retired'",
                (reservoir["id"],),
            )
        )
        limit = coverage_limit_m2(reservoir)
        if int(used["footprint"]) + footprint_m2 > limit:
            raise errors.ValidationError(
                f"footprint {footprint_m2} m2 would take reservoir"
                f" {reservoir_code} to {int(used['footprint']) + footprint_m2}"
                f" m2, past its {limit} m2 coverage cap",
                code="coverage_exceeds_cap",
            )
        return entity.create_row(
            store,
            actor,
            table="fpv_arrays",
            label="floating array",
            values={
                "code": code,
                "reservoir_id": reservoir["id"],
                "name": name,
                "module_count": module_count,
                "module_rated_w": module_rated_w,
                "float_count": float_count,
                "footprint_m2": footprint_m2,
                "tilt_tenths_deg": tilt_tenths_deg,
                "azimuth_deg": azimuth_deg,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="fpvarray.add",
            entity="fpv_array",
            detail=f"{name} on {reservoir_code}",
            present_row=lambda s, c: get_array(s, c),
        )


def _array_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            if row["reservoir_status"] != "active":
                raise errors.ConflictError(
                    f"floating reservoir {row['reservoir_code']} is"
                    f" {row['reservoir_status']}; arrays activate only"
                    " on an active reservoir",
                    code="reservoir_not_active",
                )
            moorings = store.fetch_one(
                "SELECT code FROM fpv_moorings WHERE array_id = ?"
                " AND status = 'active' LIMIT 1",
                (row["id"],),
            )
            if moorings is None:
                raise errors.ConflictError(
                    f"floating array {code} has no active mooring holding it",
                    code="array_no_active_mooring",
                )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM fpv_moorings WHERE array_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live mooring",
                    "array_moorings_live",
                ),
                (
                    "SELECT code FROM fpv_inverters WHERE array_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live inverter",
                    "array_inverters_live",
                ),
                (
                    "SELECT code FROM fpv_biofouling WHERE array_id = ?"
                    " AND status != 'closed' ORDER BY code LIMIT 1",
                    "open biofouling",
                    "array_fouling_open",
                ),
                (
                    "SELECT code FROM fpv_boat_trips WHERE array_id = ?"
                    " AND status = 'planned' ORDER BY code LIMIT 1",
                    "planned boat trip",
                    "array_trips_planned",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"floating array {code} still has {label} {found['code']}",
                        code=error,
                    )

    return guard


set_array_status = entity.status_setter(
    ARRAY_STATUSES,
    table="fpv_arrays",
    label="floating array",
    lookup=array_row,
    transitions=ARRAY_TRANSITIONS,
    audit_action="fpvarray.status",
    entity="fpv_array",
    get_one=get_array,
    guard_factory=_array_guard,
)

_MOORING_SELECT = (
    "SELECT fpv_moorings.*, fpv_arrays.code AS array_code,"
    " fpv_arrays.status AS array_status,"
    " fpv_reservoirs.code AS reservoir_code,"
    " fpv_reservoirs.max_depth_milli_m AS max_depth_milli_m"
    " FROM fpv_moorings"
    " JOIN fpv_arrays ON fpv_arrays.id = fpv_moorings.array_id"
    " JOIN fpv_reservoirs ON fpv_reservoirs.id = fpv_arrays.reservoir_id"
)
_MOORING_SPEC: entity.Spec = (
    "code",
    ("array", "array_code"),
    ("reservoir", "reservoir_code"),
    "kind",
    "anchor_type",
    "rated_load_milli_kn",
    entity.milli_field("rated_load_kn", "rated_load_milli_kn"),
    "line_length_milli_m",
    entity.milli_field("line_length_m", "line_length_milli_m"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
mooring_row = entity.row_lookup(_MOORING_SELECT, "fpv_moorings", "mooring")
require_live_mooring = entity.status_guard(
    mooring_row,
    "mooring",
    forbidden={"retired": ("mooring_retired", "is retired")},
)


def present_mooring(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MOORING_SPEC)
    latest = store.fetch_one(
        "SELECT result, tension_milli_kn, wear_bp, inspected_on"
        " FROM fpv_mooring_inspections WHERE mooring_id = ?"
        " AND status = 'verified'"
        " ORDER BY inspected_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    if latest is None:
        presented["latest_inspection_on"] = None
        presented["latest_result"] = None
        presented["tension_bp_of_rated"] = None
        presented["latest_wear_bp"] = None
    else:
        presented["latest_inspection_on"] = latest["inspected_on"]
        presented["latest_result"] = latest["result"]
        presented["tension_bp_of_rated"] = ratio_bp(
            int(latest["tension_milli_kn"]), int(row["rated_load_milli_kn"])
        )
        presented["latest_wear_bp"] = int(latest["wear_bp"])
    return presented


get_mooring = entity.derived_presenter(mooring_row, present_mooring)
list_moorings = entity.presenting_lister(
    "list_moorings",
    _MOORING_SELECT,
    _MOORING_SPEC,
    "fpv_moorings.code",
    (
        ("array_code", "fpv_arrays.code", validate.optional_code),
        ("status", "fpv_moorings.status", validate.choice_filter(ARRAY_STATUSES, "status")),
        ("kind", "fpv_moorings.kind", validate.choice_filter(MOORING_KINDS, "kind")),
    ),
    get_mooring,
)


def add_mooring(
    store: Store,
    actor: str,
    *,
    code: str,
    array_code: str,
    kind: str,
    anchor_type: str,
    rated_load_milli_kn: int,
    line_length_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOORING_KINDS, "kind")
    anchor_type = validate.require_choice(anchor_type, ANCHOR_TYPES, "anchor_type")
    require_positive(rated_load_milli_kn, "rated_load")
    require_positive(line_length_milli_m, "line_length")
    note = validate.optional_text(note, "note")
    with store.transaction():
        array = require_live_array(store, array_code)
        if kind in ("anchor_line", "elastic_line") and line_length_milli_m < int(
            array["max_depth_milli_m"]
        ):
            raise errors.ValidationError(
                f"line_length {line_length_milli_m} milli-m is shorter"
                f" than reservoir {array['reservoir_code']} maximum depth"
                f" {array['max_depth_milli_m']} milli-m",
                code="mooring_line_too_short",
            )
        return entity.create_row(
            store,
            actor,
            table="fpv_moorings",
            label="mooring",
            values={
                "code": code,
                "array_id": array["id"],
                "kind": kind,
                "anchor_type": anchor_type,
                "rated_load_milli_kn": rated_load_milli_kn,
                "line_length_milli_m": line_length_milli_m,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="fpvmooring.add",
            entity="fpv_mooring",
            detail=f"{kind} on {array_code}",
            present_row=lambda s, c: get_mooring(s, c),
        )


def _mooring_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["array_status"] == "retired":
            raise errors.ConflictError(
                f"floating array {row['array_code']} is retired",
                code="array_retired",
            )
        if target == "retired":
            pending = store.fetch_one(
                "SELECT code FROM fpv_mooring_inspections"
                " WHERE mooring_id = ? AND status = 'recorded'"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if pending is not None:
                raise errors.ConflictError(
                    f"mooring {code} still has unverified inspection"
                    f" {pending['code']}",
                    code="mooring_inspections_pending",
                )

    return guard


set_mooring_status = entity.status_setter(
    ARRAY_STATUSES,
    table="fpv_moorings",
    label="mooring",
    lookup=mooring_row,
    transitions=ARRAY_TRANSITIONS,
    audit_action="fpvmooring.status",
    entity="fpv_mooring",
    get_one=get_mooring,
    guard_factory=_mooring_guard,
)

_INVERTER_SELECT = (
    "SELECT fpv_inverters.*, fpv_arrays.code AS array_code,"
    " fpv_arrays.status AS array_status,"
    " fpv_arrays.module_count AS module_count,"
    " fpv_arrays.module_rated_w AS module_rated_w"
    " FROM fpv_inverters"
    " JOIN fpv_arrays ON fpv_arrays.id = fpv_inverters.array_id"
)
_INVERTER_SPEC: entity.Spec = (
    "code",
    ("array", "array_code"),
    "name",
    "rated_power_w",
    entity.kw_field("rated_power_kw", "rated_power_w"),
    "max_dc_voltage_v",
    "efficiency_bp",
    entity.bp_field("efficiency_percent", "efficiency_bp"),
    "platform",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
inverter_row = entity.row_lookup(_INVERTER_SELECT, "fpv_inverters", "floating inverter")


def present_inverter(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _INVERTER_SPEC)
    array_w = int(row["module_count"]) * int(row["module_rated_w"])
    presented["array_rated_power_w"] = array_w
    presented["share_bp"] = ratio_bp(int(row["rated_power_w"]), array_w)
    return presented


get_inverter = entity.derived_presenter(inverter_row, present_inverter)
list_inverters = entity.presenting_lister(
    "list_inverters",
    _INVERTER_SELECT,
    _INVERTER_SPEC,
    "fpv_inverters.code",
    (
        ("array_code", "fpv_arrays.code", validate.optional_code),
        ("status", "fpv_inverters.status", validate.choice_filter(ARRAY_STATUSES, "status")),
        (
            "platform",
            "fpv_inverters.platform",
            validate.choice_filter(INVERTER_PLATFORMS, "platform"),
        ),
    ),
    get_inverter,
)


def add_inverter(
    store: Store,
    actor: str,
    *,
    code: str,
    array_code: str,
    name: str,
    rated_power_w: int,
    max_dc_voltage_v: int,
    efficiency_bp: int,
    platform: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(rated_power_w, "rated_power")
    if not 1 <= max_dc_voltage_v <= 2000:
        raise errors.ValidationError(
            "max_dc_voltage_v must be 1..2000", code="dc_voltage_out_of_range"
        )
    if not 5000 <= efficiency_bp <= 10000:
        raise errors.ValidationError(
            "efficiency must be between 50% and 100%",
            code="efficiency_out_of_range",
        )
    platform = validate.require_choice(platform, INVERTER_PLATFORMS, "platform")
    note = validate.optional_text(note, "note")
    with store.transaction():
        array = require_live_array(store, array_code)
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(rated_power_w), 0) AS watts"
                " FROM fpv_inverters WHERE array_id = ?"
                " AND status != 'retired'",
                (array["id"],),
            )
        )
        if int(used["watts"]) + rated_power_w > array_rated_w(array):
            raise errors.ValidationError(
                f"inverter capacity {int(used['watts']) + rated_power_w} W"
                f" exceeds array {array_code} DC rating"
                f" {array_rated_w(array)} W",
                code="inverter_capacity_exceeds_array",
            )
        return entity.create_row(
            store,
            actor,
            table="fpv_inverters",
            label="floating inverter",
            values={
                "code": code,
                "array_id": array["id"],
                "name": name,
                "rated_power_w": rated_power_w,
                "max_dc_voltage_v": max_dc_voltage_v,
                "efficiency_bp": efficiency_bp,
                "platform": platform,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="fpvinverter.add",
            entity="fpv_inverter",
            detail=f"{name} on {array_code}",
            present_row=lambda s, c: get_inverter(s, c),
        )


def _inverter_guard(_store: Store, _code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["array_status"] != "active":
            raise errors.ConflictError(
                f"floating array {row['array_code']} is {row['array_status']};"
                " inverters activate only on an active array",
                code="array_not_active",
            )

    return guard


set_inverter_status = entity.status_setter(
    ARRAY_STATUSES,
    table="fpv_inverters",
    label="floating inverter",
    lookup=inverter_row,
    transitions=ARRAY_TRANSITIONS,
    audit_action="fpvinverter.status",
    entity="fpv_inverter",
    get_one=get_inverter,
    guard_factory=_inverter_guard,
)
