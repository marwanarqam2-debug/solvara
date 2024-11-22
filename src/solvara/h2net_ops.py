"""Linepack, gas purity and leakage registers.

Linepack readings are bounded by the pipeline's physical capacity
but a reading outside the operating band is flagged, not refused —
it is evidence the band was breached. Purity samples are judged
against the pipeline specification (minimum purity, maximum
oxygen) the same way. Both verify second-person. A leak names
exactly one segment or cavern; its estimate may not exceed the
hydrogen that could be there (pipeline linepack capacity, or
cavern inventory), it is subtracted from cavern inventory from
report, and closing one is second-person.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_decisions import (
    DatedDecision,
    second_person_dated_status,
)
from solvara.entity_lifecycle import (
    RECORDED_VERIFIED_LIFECYCLE,
    apply_status_change,
    check_transition,
    require_second_person,
)
from solvara.entity_present import (
    Spec,
    bp_field,
    derived_presenter,
    kg_field,
    milli_field,
    present,
    tenths_field,
)
from solvara.h2net_cavern import inventory_grams, require_live_cavern
from solvara.h2net_pipeline import require_live_pipeline, require_live_segment
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

READING_STATUSES = ("recorded", "verified", "void")
READING_TRANSITIONS = RECORDED_VERIFIED_LIFECYCLE
LEAK_SOURCES = ("joint", "valve", "corrosion", "third_party", "wellhead", "unknown")
LEAK_SEVERITIES = ("minor", "major", "critical")
LEAK_STATUSES = ("reported", "investigating", "contained", "remediated", "closed")
LEAK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating", "contained"),
    "investigating": ("contained",),
    "contained": ("remediated",),
    "remediated": ("closed",),
    "closed": (),
}

_LINEPACK_SELECT = (
    "SELECT h2n_linepack.*, h2n_pipelines.code AS pipeline_code,"
    " h2n_pipelines.linepack_capacity_grams AS capacity_grams,"
    " h2n_pipelines.linepack_min_grams AS band_min_grams,"
    " h2n_pipelines.linepack_max_grams AS band_max_grams,"
    " h2n_pipelines.design_pressure_milli_bar AS design_pressure"
    " FROM h2n_linepack"
    " JOIN h2n_pipelines ON h2n_pipelines.id = h2n_linepack.pipeline_id"
)
_LINEPACK_SPEC: Spec = (
    "code",
    ("pipeline", "pipeline_code"),
    "recorded_on",
    "quantity_grams",
    kg_field("quantity_kg", "quantity_grams"),
    "avg_pressure_milli_bar",
    milli_field("avg_pressure_bar", "avg_pressure_milli_bar"),
    "temperature_tenths_c",
    tenths_field("temperature_c", "temperature_tenths_c"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
linepack_row = entity.row_lookup(_LINEPACK_SELECT, "h2n_linepack", "linepack record")


def present_linepack(_store: Store, row: Row) -> Payload:
    presented = present(row, _LINEPACK_SPEC)
    quantity = int(row["quantity_grams"])
    presented["capacity_bp"] = ratio_bp(quantity, int(row["capacity_grams"]))
    presented["within_band"] = int(row["band_min_grams"]) <= quantity <= int(row["band_max_grams"])
    presented["below_band_grams"] = max(0, int(row["band_min_grams"]) - quantity)
    presented["above_band_grams"] = max(0, quantity - int(row["band_max_grams"]))
    presented["pressure_above_design"] = int(row["avg_pressure_milli_bar"]) > int(
        row["design_pressure"]
    )
    return presented


get_linepack = derived_presenter(linepack_row, present_linepack)
list_linepack = entity.presenting_lister(
    "list_linepack",
    _LINEPACK_SELECT,
    _LINEPACK_SPEC,
    "h2n_linepack.recorded_on, h2n_linepack.code",
    (
        ("pipeline_code", "h2n_pipelines.code", validate.optional_code),
        ("status", "h2n_linepack.status", validate.choice_filter(READING_STATUSES, "status")),
    ),
    get_linepack,
)


def add_linepack(
    store: Store,
    actor: str,
    *,
    code: str,
    pipeline_code: str,
    recorded_on: str,
    quantity_grams: int,
    avg_pressure_milli_bar: int,
    temperature_tenths_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(recorded_on, "recorded_on").isoformat()
    require_non_negative(quantity_grams, "quantity")
    require_positive(avg_pressure_milli_bar, "avg_pressure")
    if not -500 <= temperature_tenths_c <= 1000:
        raise errors.ValidationError(
            "temperature must be between -50.0C and 100.0C",
            code="temperature_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        pipeline = require_live_pipeline(store, pipeline_code)
        if quantity_grams > int(pipeline["linepack_capacity_grams"]):
            raise errors.ValidationError(
                f"quantity {quantity_grams} g exceeds pipeline {pipeline_code}"
                f" linepack capacity {pipeline['linepack_capacity_grams']} g",
                code="linepack_exceeds_capacity",
            )
        existing = store.fetch_one(
            "SELECT code FROM h2n_linepack WHERE pipeline_id = ?"
            " AND recorded_on = ? AND status != 'void'",
            (pipeline["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"pipeline {pipeline_code} already has linepack record"
                f" {existing['code']} on {day}",
                code="linepack_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="h2n_linepack",
            label="linepack record",
            values={
                "code": code,
                "pipeline_id": pipeline["id"],
                "recorded_on": day,
                "quantity_grams": quantity_grams,
                "avg_pressure_milli_bar": avg_pressure_milli_bar,
                "temperature_tenths_c": temperature_tenths_c,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="h2linepack.add",
            entity="h2n_linepack",
            detail=f"{quantity_grams} g on {pipeline_code} at {day}",
            present_row=lambda s, c: get_linepack(s, c),
        )


_LINEPACK_DECISION = DatedDecision(
    anchor_column="recorded_on",
    audit_action="h2linepack.status",
    before_code="verified_before_recorded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="h2n_linepack",
    label="linepack record",
    message="linepack record {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="h2n_linepack",
    transitions=READING_TRANSITIONS,
)


def set_linepack_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, READING_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=linepack_row,
        get_one=get_linepack,
        code=code,
        target=target,
        on=on,
        decision=_LINEPACK_DECISION,
    )


_PURITY_SELECT = (
    "SELECT h2n_purity.*, h2n_pipelines.code AS pipeline_code,"
    " h2n_segments.code AS segment_code,"
    " h2n_pipelines.min_purity_bp AS spec_min_purity_bp,"
    " h2n_pipelines.max_oxygen_ppm AS spec_max_oxygen_ppm"
    " FROM h2n_purity"
    " JOIN h2n_pipelines ON h2n_pipelines.id = h2n_purity.pipeline_id"
    " LEFT JOIN h2n_segments ON h2n_segments.id = h2n_purity.segment_id"
)
_PURITY_SPEC: Spec = (
    "code",
    ("pipeline", "pipeline_code"),
    ("segment", "segment_code"),
    "sampled_on",
    "purity_bp",
    bp_field("purity_percent", "purity_bp"),
    "oxygen_ppm",
    "water_ppm",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
purity_row = entity.row_lookup(_PURITY_SELECT, "h2n_purity", "purity sample")


def present_purity(_store: Store, row: Row) -> Payload:
    presented = present(row, _PURITY_SPEC)
    presented["purity_margin_bp"] = int(row["purity_bp"]) - int(row["spec_min_purity_bp"])
    presented["oxygen_margin_ppm"] = int(row["spec_max_oxygen_ppm"]) - int(row["oxygen_ppm"])
    presented["meets_spec"] = int(row["purity_bp"]) >= int(row["spec_min_purity_bp"]) and int(
        row["oxygen_ppm"]
    ) <= int(row["spec_max_oxygen_ppm"])
    return presented


get_purity = derived_presenter(purity_row, present_purity)
list_purity = entity.presenting_lister(
    "list_purity",
    _PURITY_SELECT,
    _PURITY_SPEC,
    "h2n_purity.sampled_on, h2n_purity.code",
    (
        ("pipeline_code", "h2n_pipelines.code", validate.optional_code),
        ("segment_code", "h2n_segments.code", validate.optional_code),
        ("status", "h2n_purity.status", validate.choice_filter(READING_STATUSES, "status")),
    ),
    get_purity,
)


def add_purity(
    store: Store,
    actor: str,
    *,
    code: str,
    pipeline_code: str,
    segment_code: str | None,
    sampled_on: str,
    purity_bp: int,
    oxygen_ppm: int,
    water_ppm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(sampled_on, "sampled_on").isoformat()
    if not 0 <= purity_bp <= 10000:
        raise errors.ValidationError(
            "purity must be between 0% and 100%", code="purity_out_of_range"
        )
    require_non_negative(oxygen_ppm, "oxygen")
    require_non_negative(water_ppm, "water")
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
        return entity.create_row(
            store,
            actor,
            table="h2n_purity",
            label="purity sample",
            values={
                "code": code,
                "pipeline_id": pipeline["id"],
                "segment_id": segment["id"] if segment else None,
                "sampled_on": day,
                "purity_bp": purity_bp,
                "oxygen_ppm": oxygen_ppm,
                "water_ppm": water_ppm,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="h2purity.add",
            entity="h2n_purity",
            detail=f"{purity_bp} bp purity on {pipeline_code} at {day}",
            present_row=lambda s, c: get_purity(s, c),
        )


_PURITY_DECISION = DatedDecision(
    anchor_column="sampled_on",
    audit_action="h2purity.status",
    before_code="verified_before_sampled",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="h2n_purity",
    label="purity sample",
    message="purity sample {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="h2n_purity",
    transitions=READING_TRANSITIONS,
)


def set_purity_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, READING_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=purity_row,
        get_one=get_purity,
        code=code,
        target=target,
        on=on,
        decision=_PURITY_DECISION,
    )


_LEAK_SELECT = (
    "SELECT h2n_leaks.*, h2n_segments.code AS segment_code,"
    " h2n_segments.pipeline_id AS pipeline_id,"
    " h2n_caverns.code AS cavern_code FROM h2n_leaks"
    " LEFT JOIN h2n_segments ON h2n_segments.id = h2n_leaks.segment_id"
    " LEFT JOIN h2n_caverns ON h2n_caverns.id = h2n_leaks.cavern_id"
)
_LEAK_SPEC: Spec = (
    "code",
    ("segment", "segment_code"),
    ("cavern", "cavern_code"),
    "source",
    "detected_on",
    "estimated_grams",
    kg_field("estimated_kg", "estimated_grams"),
    "severity",
    "status",
    "contained_on",
    "closed_by",
    "closed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
leak_row = entity.row_lookup(_LEAK_SELECT, "h2n_leaks", "hydrogen leak")


def present_leak(store: Store, row: Row) -> Payload:
    presented = present(row, _LEAK_SPEC)
    presented["open"] = row["status"] != "closed"
    if row["cavern_id"] is not None:
        presented["cavern_inventory_grams"] = inventory_grams(store, row["cavern_id"])
    else:
        presented["cavern_inventory_grams"] = None
    return presented


get_leak = derived_presenter(leak_row, present_leak)
list_leaks = entity.presenting_lister(
    "list_leaks",
    _LEAK_SELECT,
    _LEAK_SPEC,
    "h2n_leaks.detected_on, h2n_leaks.code",
    (
        ("segment_code", "h2n_segments.code", validate.optional_code),
        ("cavern_code", "h2n_caverns.code", validate.optional_code),
        ("status", "h2n_leaks.status", validate.choice_filter(LEAK_STATUSES, "status")),
        ("severity", "h2n_leaks.severity", validate.choice_filter(LEAK_SEVERITIES, "severity")),
    ),
    get_leak,
)


def add_leak(
    store: Store,
    actor: str,
    *,
    code: str,
    segment_code: str | None,
    cavern_code: str | None,
    source: str,
    detected_on: str,
    estimated_grams: int,
    severity: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    if (segment_code is None) == (cavern_code is None):
        raise errors.ValidationError(
            "a leak names exactly one of --segment or --cavern",
            code="leak_target_ambiguous",
        )
    source = validate.require_choice(source, LEAK_SOURCES, "source")
    severity = validate.require_choice(severity, LEAK_SEVERITIES, "severity")
    day = parse_day(detected_on, "detected_on").isoformat()
    require_positive(estimated_grams, "estimated")
    note = validate.optional_text(note, "note")
    with store.transaction():
        segment = require_live_segment(store, segment_code) if segment_code else None
        cavern = require_live_cavern(store, cavern_code) if cavern_code else None
        if segment is not None:
            pipeline = require_live_pipeline(store, str(segment["pipeline_code"]))
            if estimated_grams > int(pipeline["linepack_capacity_grams"]):
                raise errors.ValidationError(
                    f"estimated leakage {estimated_grams} g exceeds pipeline"
                    f" {segment['pipeline_code']} linepack capacity"
                    f" {pipeline['linepack_capacity_grams']} g",
                    code="leakage_exceeds_linepack",
                )
        if cavern is not None:
            inventory = inventory_grams(store, cavern["id"])
            if estimated_grams > inventory:
                raise errors.ValidationError(
                    f"estimated leakage {estimated_grams} g exceeds cavern"
                    f" {cavern_code} inventory {inventory} g",
                    code="leakage_exceeds_inventory",
                )
        return entity.create_row(
            store,
            actor,
            table="h2n_leaks",
            label="hydrogen leak",
            values={
                "code": code,
                "segment_id": segment["id"] if segment else None,
                "cavern_id": cavern["id"] if cavern else None,
                "source": source,
                "detected_on": day,
                "estimated_grams": estimated_grams,
                "severity": severity,
                "status": "reported",
                "contained_on": None,
                "closed_by": None,
                "closed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="h2leak.add",
            entity="h2n_leak",
            detail=f"{severity} leak at {segment_code or cavern_code} on {day}",
            present_row=lambda s, c: get_leak(s, c),
        )


def set_leak_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LEAK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = leak_row(store, code)
        check_transition("hydrogen leak", code, str(row["status"]), target, LEAK_TRANSITIONS)
        if day < str(row["detected_on"]):
            raise errors.ValidationError(
                f"on {day} precedes detected_on {row['detected_on']}",
                code="leak_status_before_detected",
            )
        extra: dict[str, object] = {}
        if target == "contained":
            extra = {"contained_on": day}
        if target == "closed":
            require_second_person(
                row["created_by"],
                actor,
                f"hydrogen leak {code} was reported by {actor};" " a second person must close it",
            )
            extra = {"closed_by": actor, "closed_on": day}
        apply_status_change(
            store,
            actor,
            table="h2n_leaks",
            label="hydrogen leak",
            row=row,
            target=target,
            transitions=LEAK_TRANSITIONS,
            audit_action="h2leak.status",
            entity="h2n_leak",
            extra=extra,
        )
        return get_leak(store, code)
