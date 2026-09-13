"""Hydrogen pipeline segments and compressor stations.

Split from the pipeline register (h2net_backbone, re-exported
here) at the backbone seam. Every segment and compressor is
bounded by its pipeline's design pressure and flow cap at
registration and activates only on an active pipeline, so a
retired or suspended pipeline cannot quietly acquire live plant.
Segment retirement is refused while leaks are open or compressors
live on it.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.h2net_backbone import PIPELINE_STATUSES as PIPELINE_STATUSES
from solvara.h2net_backbone import PIPELINE_TRANSITIONS as PIPELINE_TRANSITIONS
from solvara.h2net_backbone import add_pipeline as add_pipeline
from solvara.h2net_backbone import get_pipeline as get_pipeline
from solvara.h2net_backbone import list_pipelines as list_pipelines
from solvara.h2net_backbone import pipeline_row as pipeline_row
from solvara.h2net_backbone import present_pipeline as present_pipeline
from solvara.h2net_backbone import require_active_pipeline as require_active_pipeline
from solvara.h2net_backbone import require_live_pipeline as require_live_pipeline
from solvara.h2net_backbone import set_pipeline_status as set_pipeline_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_positive

from solvara.h2net_pipeline_records import (
    PLANNED_STATUSES as PLANNED_STATUSES,
    PLANNED_TRANSITIONS as PLANNED_TRANSITIONS,
    SEGMENT_MATERIALS as SEGMENT_MATERIALS,
    _SEGMENT_SELECT as _SEGMENT_SELECT,
    _SEGMENT_SPEC as _SEGMENT_SPEC,
    segment_row as segment_row,
    require_live_segment as require_live_segment,
    require_active_segment as require_active_segment,
    present_segment as present_segment,
    get_segment as get_segment,
    list_segments as list_segments,
    _check_segment_bounds as _check_segment_bounds,
    add_segment as add_segment,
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
            blockers = (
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
            )
            entity.require_no_blockers(store, row, "pipeline segment", blockers)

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
