"""Hydrogen pipeline segments and compressor stations.

Split from ``h2net_pipeline`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``h2net_pipeline``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_lifecycle import PLANNED_ACTIVE_LIFECYCLE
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
from solvara.units import ratio_bp, require_positive

PLANNED_STATUSES = entity.PLANNED_STATUSES
PLANNED_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE
SEGMENT_MATERIALS = ("carbon_steel", "stainless_steel", "composite", "lined")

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
