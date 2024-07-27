"""Hydrogen pipeline register: the network backbone.

Split from h2net_pipeline at the backbone seam: segments and
compressor stations stay there, re-exporting this register. A
pipeline carries its design pressure, daily flow cap, linepack
band and gas-quality specification (minimum purity, maximum
oxygen); segment lengths and firm bookings are summed against it
in presentation, never stored as counters. Retirement is refused
while segments, compressors, caverns or bookings are live.
"""

from __future__ import annotations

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
