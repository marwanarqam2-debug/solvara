"""Hydrogen pipelines, segments and compressor stations.

A pipeline carries its design pressure, daily flow cap, linepack
band and gas-quality specification (minimum purity, maximum
oxygen); every segment and compressor registered against it is
bounded by those numbers at registration and again at activation,
so a retired or suspended pipeline cannot quietly acquire live
plant. Segment lengths are summed against the pipeline length in
presentation, never stored as a counter. Retirement is refused
while segments, compressors, caverns, bookings or leaks are live.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import (
    format_kg,
    ratio_bp,
    require_non_negative,
    require_positive,
)

PIPELINE_STATUSES = ("draft", "active", "suspended", "retired")
PIPELINE_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
PLANNED_STATUSES = ("planned", "active", "maintenance", "retired")
PLANNED_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE
SEGMENT_MATERIALS = ("carbon_steel", "stainless_steel", "composite", "lined")

_PIPELINE_SELECT = (
    "SELECT h2n_pipelines.*, sites.code AS site_code,"
    " sites.status AS site_status FROM h2n_pipelines"
    " JOIN sites ON sites.id = h2n_pipelines.site_id"
)
_PIPELINE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "design_pressure_milli_bar",
    entity.milli_field("design_pressure_bar", "design_pressure_milli_bar"),
    "max_flow_grams_per_day",
    entity.kg_field("max_flow_kg_per_day", "max_flow_grams_per_day"),
    "length_milli_km",
    entity.milli_field("length_km", "length_milli_km"),
    "linepack_capacity_grams",
    entity.kg_field("linepack_capacity_kg", "linepack_capacity_grams"),
    "linepack_min_grams",
    entity.kg_field("linepack_min_kg", "linepack_min_grams"),
    "linepack_max_grams",
    entity.kg_field("linepack_max_kg", "linepack_max_grams"),
    "min_purity_bp",
    entity.bp_field("min_purity_percent", "min_purity_bp"),
    "max_oxygen_ppm",
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
pipeline_row = entity.row_lookup(_PIPELINE_SELECT, "h2n_pipelines", "hydrogen pipeline")
require_live_pipeline = entity.status_guard(
    pipeline_row,
    "hydrogen pipeline",
    forbidden={"retired": ("pipeline_retired", "is retired")},
)
require_active_pipeline = entity.status_guard(
    pipeline_row,
    "hydrogen pipeline",
    forbidden={"retired": ("pipeline_retired", "is retired")},
    required=("active", "pipeline_not_active", "; this needs an active pipeline"),
)


def present_pipeline(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PIPELINE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM h2n_segments WHERE pipeline_id = ?"
            "   AND status != 'retired') AS segments,"
            " (SELECT COUNT(*) FROM h2n_segments WHERE pipeline_id = ?"
            "   AND status = 'active') AS active_segments,"
            " (SELECT COALESCE(SUM(length_milli_km), 0) FROM h2n_segments"
            "   WHERE pipeline_id = ? AND status != 'retired') AS segment_length,"
            " (SELECT COUNT(*) FROM h2n_compressors WHERE pipeline_id = ?"
            "   AND status = 'active') AS compressors,"
            " (SELECT COUNT(*) FROM h2n_caverns WHERE pipeline_id = ?"
            "   AND status = 'active') AS caverns,"
            " (SELECT COALESCE(SUM(capacity_grams_per_day), 0) FROM h2n_bookings"
            "   WHERE pipeline_id = ? AND status = 'active' AND kind = 'firm')"
            "   AS firm_booked,"
            " (SELECT COUNT(*) FROM h2n_leaks JOIN h2n_segments"
            "   ON h2n_segments.id = h2n_leaks.segment_id"
            "   WHERE h2n_segments.pipeline_id = ? AND h2n_leaks.status != 'closed')"
            "   AS open_leaks,"
            " (SELECT COUNT(*) FROM h2n_leaks JOIN h2n_segments"
            "   ON h2n_segments.id = h2n_leaks.segment_id"
            "   WHERE h2n_segments.pipeline_id = ? AND h2n_leaks.status != 'closed'"
            "   AND h2n_leaks.severity IN ('major','critical')) AS serious_leaks",
            (row["id"],) * 8,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "segments",
            "active_segments",
            "compressors",
            "caverns",
            "open_leaks",
            "serious_leaks",
        )
    )
    presented["segment_length_milli_km"] = int(totals["segment_length"])
    presented["segment_cover_bp"] = ratio_bp(
        int(totals["segment_length"]), int(row["length_milli_km"])
    )
    firm = int(totals["firm_booked"])
    presented["firm_booked_grams_per_day"] = firm
    presented["firm_booked_kg_per_day"] = format_kg(firm)
    presented["firm_booked_bp"] = ratio_bp(firm, int(row["max_flow_grams_per_day"]))
    latest_pack = store.fetch_one(
        "SELECT quantity_grams, recorded_on FROM h2n_linepack"
        " WHERE pipeline_id = ? AND status = 'verified'"
        " ORDER BY recorded_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    if latest_pack is None:
        presented["latest_linepack_grams"] = None
        presented["latest_linepack_on"] = None
        presented["linepack_within_band"] = None
    else:
        quantity = int(latest_pack["quantity_grams"])
        presented["latest_linepack_grams"] = quantity
        presented["latest_linepack_on"] = latest_pack["recorded_on"]
        presented["linepack_within_band"] = (
            int(row["linepack_min_grams"]) <= quantity <= int(row["linepack_max_grams"])
        )
    latest_purity = store.fetch_one(
        "SELECT purity_bp, oxygen_ppm, sampled_on FROM h2n_purity"
        " WHERE pipeline_id = ? AND status = 'verified'"
        " ORDER BY sampled_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    if latest_purity is None:
        presented["latest_purity_bp"] = None
        presented["latest_purity_on"] = None
        presented["purity_meets_spec"] = None
    else:
        presented["latest_purity_bp"] = int(latest_purity["purity_bp"])
        presented["latest_purity_on"] = latest_purity["sampled_on"]
        presented["purity_meets_spec"] = int(latest_purity["purity_bp"]) >= int(
            row["min_purity_bp"]
        ) and int(latest_purity["oxygen_ppm"]) <= int(row["max_oxygen_ppm"])
    return presented


get_pipeline = entity.derived_presenter(pipeline_row, present_pipeline)
list_pipelines = entity.presenting_lister(
    "list_pipelines",
    _PIPELINE_SELECT,
    _PIPELINE_SPEC,
    "h2n_pipelines.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "h2n_pipelines.status",
            validate.choice_filter(PIPELINE_STATUSES, "status"),
        ),
    ),
    get_pipeline,
)


def add_pipeline(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    design_pressure_milli_bar: int,
    max_flow_grams_per_day: int,
    length_milli_km: int,
    linepack_capacity_grams: int,
    linepack_min_grams: int,
    linepack_max_grams: int,
    min_purity_bp: int,
    max_oxygen_ppm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(design_pressure_milli_bar, "design_pressure")
    require_positive(max_flow_grams_per_day, "max_flow")
    require_positive(length_milli_km, "length")
    require_positive(linepack_capacity_grams, "linepack_capacity")
    require_non_negative(linepack_min_grams, "linepack_min")
    require_positive(linepack_max_grams, "linepack_max")
    if linepack_min_grams > linepack_max_grams:
        raise errors.ValidationError(
            "linepack_min exceeds linepack_max", code="linepack_band_inverted"
        )
    if linepack_max_grams > linepack_capacity_grams:
        raise errors.ValidationError(
            "linepack_max exceeds linepack_capacity",
            code="linepack_max_exceeds_capacity",
        )
    if not 9000 <= min_purity_bp <= 10000:
        raise errors.ValidationError(
            "min_purity must be between 90% and 100%", code="min_purity_out_of_range"
        )
    require_non_negative(max_oxygen_ppm, "max_oxygen")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="h2n_pipelines",
            label="hydrogen pipeline",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "design_pressure_milli_bar": design_pressure_milli_bar,
                "max_flow_grams_per_day": max_flow_grams_per_day,
                "length_milli_km": length_milli_km,
                "linepack_capacity_grams": linepack_capacity_grams,
                "linepack_min_grams": linepack_min_grams,
                "linepack_max_grams": linepack_max_grams,
                "min_purity_bp": min_purity_bp,
                "max_oxygen_ppm": max_oxygen_ppm,
                "status": "draft",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="h2pipeline.add",
            entity="h2n_pipeline",
            detail=f"{name} at {site_code}",
            present_row=lambda s, c: get_pipeline(s, c),
        )


def set_pipeline_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PIPELINE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = pipeline_row(store, code)
        entity.check_transition(
            "hydrogen pipeline", code, str(row["status"]), target, PIPELINE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            if row["commissioned_on"] is None:
                extra = {"commissioned_on": day}
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM h2n_segments WHERE pipeline_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live segment",
                    "pipeline_segments_live",
                ),
                (
                    "SELECT code FROM h2n_compressors WHERE pipeline_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live compressor",
                    "pipeline_compressors_live",
                ),
                (
                    "SELECT code FROM h2n_caverns WHERE pipeline_id = ?"
                    " AND status NOT IN ('retired') ORDER BY code LIMIT 1",
                    "live cavern",
                    "pipeline_caverns_live",
                ),
                (
                    "SELECT code FROM h2n_bookings WHERE pipeline_id = ?"
                    " AND status IN ('draft','active','suspended')"
                    " ORDER BY code LIMIT 1",
                    "open booking",
                    "pipeline_bookings_open",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"hydrogen pipeline {code} still has {label} {found['code']}",
                        code=error,
                    )
        entity.apply_status_change(
            store,
            actor,
            table="h2n_pipelines",
            label="hydrogen pipeline",
            row=row,
            target=target,
            transitions=PIPELINE_TRANSITIONS,
            audit_action="h2pipeline.status",
            entity="h2n_pipeline",
            extra=extra,
        )
        return get_pipeline(store, code)


_SEGMENT_SELECT = (
    "SELECT h2n_segments.*, h2n_pipelines.code AS pipeline_code,"
    " h2n_pipelines.status AS pipeline_status,"
    " h2n_pipelines.design_pressure_milli_bar AS design_pressure,"
    " h2n_pipelines.max_flow_grams_per_day AS pipeline_max_flow"
    " FROM h2n_segments"
    " JOIN h2n_pipelines ON h2n_pipelines.id = h2n_segments.pipeline_id"
)
_SEGMENT_SPEC: entity.Spec = (
    "code",
    ("pipeline", "pipeline_code"),
    "name",
    "from_node",
    "to_node",
    "length_milli_km",
    entity.milli_field("length_km", "length_milli_km"),
    "diameter_milli_mm",
    entity.milli_field("diameter_mm", "diameter_milli_mm"),
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "max_flow_grams_per_day",
    entity.kg_field("max_flow_kg_per_day", "max_flow_grams_per_day"),
    "material",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
segment_row = entity.row_lookup(_SEGMENT_SELECT, "h2n_segments", "pipeline segment")
require_live_segment = entity.status_guard(
    segment_row,
    "pipeline segment",
    forbidden={"retired": ("segment_retired", "is retired")},
)
require_active_segment = entity.status_guard(
    segment_row,
    "pipeline segment",
    forbidden={"retired": ("segment_retired", "is retired")},
    required=("active", "segment_not_active", "; this needs an active segment"),
)


def present_segment(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SEGMENT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM h2n_compressors WHERE segment_id = ?"
            "   AND status != 'retired') AS compressors,"
            " (SELECT COUNT(*) FROM h2n_leaks WHERE segment_id = ?"
            "   AND status != 'closed') AS open_leaks,"
            " (SELECT COALESCE(SUM(estimated_grams), 0) FROM h2n_leaks"
            "   WHERE segment_id = ?) AS leaked",
            (row["id"],) * 3,
        )
    )
    presented["compressors"] = int(totals["compressors"])
    presented["open_leaks"] = int(totals["open_leaks"])
    presented["leaked_grams"] = int(totals["leaked"])
    presented["flow_share_bp"] = ratio_bp(
        int(row["max_flow_grams_per_day"]), int(row["pipeline_max_flow"])
    )
    return presented


get_segment = entity.derived_presenter(segment_row, present_segment)
list_segments = entity.presenting_lister(
    "list_segments",
    _SEGMENT_SELECT,
    _SEGMENT_SPEC,
    "h2n_segments.code",
    (
        ("pipeline_code", "h2n_pipelines.code", validate.optional_code),
        ("status", "h2n_segments.status", validate.choice_filter(PLANNED_STATUSES, "status")),
        (
            "material",
            "h2n_segments.material",
            validate.choice_filter(SEGMENT_MATERIALS, "material"),
        ),
    ),
    get_segment,
)


def _check_segment_bounds(pipeline: Row, max_pressure: int, max_flow: int) -> None:
    if max_pressure > int(pipeline["design_pressure_milli_bar"]):
        raise errors.ValidationError(
            f"max_pressure {max_pressure} milli-bar exceeds pipeline"
            f" {pipeline['code']} design pressure"
            f" {pipeline['design_pressure_milli_bar']} milli-bar",
            code="segment_pressure_exceeds_design",
        )
    if max_flow > int(pipeline["max_flow_grams_per_day"]):
        raise errors.ValidationError(
            f"max_flow {max_flow} g/day exceeds pipeline {pipeline['code']}"
            f" cap {pipeline['max_flow_grams_per_day']} g/day",
            code="segment_flow_exceeds_pipeline",
        )


def add_segment(
    store: Store,
    actor: str,
    *,
    code: str,
    pipeline_code: str,
    name: str,
    from_node: str,
    to_node: str,
    length_milli_km: int,
    diameter_milli_mm: int,
    max_pressure_milli_bar: int,
    max_flow_grams_per_day: int,
    material: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    from_node = validate.require_name(from_node, "from_node")
    to_node = validate.require_name(to_node, "to_node")
    if from_node == to_node:
        raise errors.ValidationError("from_node and to_node must differ", code="segment_nodes_same")
    require_positive(length_milli_km, "length")
    require_positive(diameter_milli_mm, "diameter")
    require_positive(max_pressure_milli_bar, "max_pressure")
    require_positive(max_flow_grams_per_day, "max_flow")
    material = validate.require_choice(material, SEGMENT_MATERIALS, "material")
    note = validate.optional_text(note, "note")
    with store.transaction():
        pipeline = require_live_pipeline(store, pipeline_code)
        _check_segment_bounds(pipeline, max_pressure_milli_bar, max_flow_grams_per_day)
        return entity.create_row(
            store,
            actor,
            table="h2n_segments",
            label="pipeline segment",
            values={
                "code": code,
                "pipeline_id": pipeline["id"],
                "name": name,
                "from_node": from_node,
                "to_node": to_node,
                "length_milli_km": length_milli_km,
                "diameter_milli_mm": diameter_milli_mm,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "max_flow_grams_per_day": max_flow_grams_per_day,
                "material": material,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="h2segment.add",
            entity="h2n_segment",
            detail=f"{from_node}->{to_node} on {pipeline_code}",
            present_row=lambda s, c: get_segment(s, c),
        )


def _segment_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["pipeline_status"] != "active":
            raise errors.ConflictError(
                f"hydrogen pipeline {row['pipeline_code']} is {row['pipeline_status']};"
                " segments activate only on an active pipeline",
                code="pipeline_not_active",
            )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM h2n_leaks WHERE segment_id = ?"
                    " AND status != 'closed' ORDER BY code LIMIT 1",
                    "open leak",
                    "segment_leaks_open",
                ),
                (
                    "SELECT code FROM h2n_compressors WHERE segment_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live compressor",
                    "segment_compressors_live",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"pipeline segment {code} still has {label} {found['code']}",
                        code=error,
                    )

    return guard


set_segment_status = entity.status_setter(
    PLANNED_STATUSES,
    table="h2n_segments",
    label="pipeline segment",
    lookup=segment_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="h2segment.status",
    entity="h2n_segment",
    get_one=get_segment,
    guard_factory=_segment_guard,
)

_COMPRESSOR_SELECT = (
    "SELECT h2n_compressors.*, h2n_pipelines.code AS pipeline_code,"
    " h2n_pipelines.status AS pipeline_status,"
    " h2n_segments.code AS segment_code FROM h2n_compressors"
    " JOIN h2n_pipelines ON h2n_pipelines.id = h2n_compressors.pipeline_id"
    " LEFT JOIN h2n_segments ON h2n_segments.id = h2n_compressors.segment_id"
)
_COMPRESSOR_SPEC: entity.Spec = (
    "code",
    ("pipeline", "pipeline_code"),
    ("segment", "segment_code"),
    "name",
    "rated_power_w",
    entity.kw_field("rated_power_kw", "rated_power_w"),
    "max_discharge_milli_bar",
    entity.milli_field("max_discharge_bar", "max_discharge_milli_bar"),
    "max_flow_grams_per_day",
    entity.kg_field("max_flow_kg_per_day", "max_flow_grams_per_day"),
    "efficiency_bp",
    entity.bp_field("efficiency_percent", "efficiency_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
compressor_row = entity.row_lookup(_COMPRESSOR_SELECT, "h2n_compressors", "compressor station")
get_compressor = entity.presenter(compressor_row, _COMPRESSOR_SPEC)
list_compressors = entity.lister(
    "list_compressors",
    _COMPRESSOR_SELECT,
    _COMPRESSOR_SPEC,
    "h2n_compressors.code",
    (
        ("pipeline_code", "h2n_pipelines.code", validate.optional_code),
        ("segment_code", "h2n_segments.code", validate.optional_code),
        (
            "status",
            "h2n_compressors.status",
            validate.choice_filter(PLANNED_STATUSES, "status"),
        ),
    ),
)


def add_compressor(
    store: Store,
    actor: str,
    *,
    code: str,
    pipeline_code: str,
    segment_code: str | None,
    name: str,
    rated_power_w: int,
    max_discharge_milli_bar: int,
    max_flow_grams_per_day: int,
    efficiency_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(rated_power_w, "rated_power")
    require_positive(max_discharge_milli_bar, "max_discharge")
    require_positive(max_flow_grams_per_day, "max_flow")
    if not 1000 <= efficiency_bp <= 10000:
        raise errors.ValidationError(
            "efficiency must be between 10% and 100%", code="efficiency_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        pipeline = require_live_pipeline(store, pipeline_code)
        segment = require_live_segment(store, segment_code) if segment_code else None
        if segment is not None and segment["pipeline_code"] != pipeline_code:
            raise errors.ValidationError(
                f"segment {segment_code} is on pipeline {segment['pipeline_code']},"
                f" not {pipeline_code}",
                code="segment_pipeline_mismatch",
            )
        if max_discharge_milli_bar > int(pipeline["design_pressure_milli_bar"]):
            raise errors.ValidationError(
                f"max_discharge {max_discharge_milli_bar} milli-bar exceeds pipeline"
                f" {pipeline_code} design pressure"
                f" {pipeline['design_pressure_milli_bar']} milli-bar",
                code="compressor_discharge_exceeds_design",
            )
        if max_flow_grams_per_day > int(pipeline["max_flow_grams_per_day"]):
            raise errors.ValidationError(
                f"max_flow {max_flow_grams_per_day} g/day exceeds pipeline"
                f" {pipeline_code} cap {pipeline['max_flow_grams_per_day']} g/day",
                code="compressor_flow_exceeds_pipeline",
            )
        return entity.create_row(
            store,
            actor,
            table="h2n_compressors",
            label="compressor station",
            values={
                "code": code,
                "pipeline_id": pipeline["id"],
                "segment_id": segment["id"] if segment else None,
                "name": name,
                "rated_power_w": rated_power_w,
                "max_discharge_milli_bar": max_discharge_milli_bar,
                "max_flow_grams_per_day": max_flow_grams_per_day,
                "efficiency_bp": efficiency_bp,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="h2compressor.add",
            entity="h2n_compressor",
            detail=f"{name} on {pipeline_code}",
            present_row=lambda s, c: get_compressor(s, c),
        )


def _compressor_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["pipeline_status"] != "active":
            raise errors.ConflictError(
                f"hydrogen pipeline {row['pipeline_code']} is {row['pipeline_status']};"
                " compressors activate only on an active pipeline",
                code="pipeline_not_active",
            )

    return guard


set_compressor_status = entity.status_setter(
    PLANNED_STATUSES,
    table="h2n_compressors",
    label="compressor station",
    lookup=compressor_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="h2compressor.status",
    entity="h2n_compressor",
    get_one=get_compressor,
    guard_factory=_compressor_guard,
)
