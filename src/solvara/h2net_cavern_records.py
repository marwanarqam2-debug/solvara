"""Salt caverns and their injection/withdrawal ledger.

Split from ``h2net_cavern`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``h2net_cavern``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.entity_lifecycle import (
    CONFIRMED_LOCKED_LIFECYCLE,
    CONFIRMED_LOCKED_STATUSES,
    DRAFT_ACTIVE_LIFECYCLE,
)
from solvara.h2net_pipeline import require_live_pipeline
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kg, ratio_bp, require_non_negative, require_positive

CAVERN_STATUSES = entity.DRAFT_ACTIVE_STATUSES
CAVERN_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
MOVE_KINDS = ("injection", "withdrawal")
MOVE_STATUSES = CONFIRMED_LOCKED_STATUSES
MOVE_TRANSITIONS = CONFIRMED_LOCKED_LIFECYCLE


def inventory_grams(store: Store, cavern_id: object) -> int:
    """Net cavern inventory: confirmed moves minus leakage estimates."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(CASE kind WHEN 'injection'"
            "     THEN quantity_grams ELSE -quantity_grams END), 0)"
            "   FROM h2n_cavern_moves WHERE cavern_id = ?"
            "   AND status IN ('confirmed','locked')) AS moved,"
            " (SELECT COALESCE(SUM(estimated_grams), 0) FROM h2n_leaks"
            "   WHERE cavern_id = ?) AS leaked",
            (cavern_id, cavern_id),
        )
    )
    return int(row["moved"]) - int(row["leaked"])


_CAVERN_SELECT = (
    "SELECT h2n_caverns.*, sites.code AS site_code,"
    " sites.status AS site_status, h2n_pipelines.code AS pipeline_code,"
    " h2n_pipelines.status AS pipeline_status FROM h2n_caverns"
    " JOIN sites ON sites.id = h2n_caverns.site_id"
    " LEFT JOIN h2n_pipelines ON h2n_pipelines.id = h2n_caverns.pipeline_id"
)
_CAVERN_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("pipeline", "pipeline_code"),
    "name",
    "working_capacity_grams",
    entity.kg_field("working_capacity_kg", "working_capacity_grams"),
    "cushion_grams",
    entity.kg_field("cushion_kg", "cushion_grams"),
    "max_injection_grams_per_day",
    entity.kg_field("max_injection_kg_per_day", "max_injection_grams_per_day"),
    "max_withdrawal_grams_per_day",
    entity.kg_field("max_withdrawal_kg_per_day", "max_withdrawal_grams_per_day"),
    "min_pressure_milli_bar",
    entity.milli_field("min_pressure_bar", "min_pressure_milli_bar"),
    "max_pressure_milli_bar",
    entity.milli_field("max_pressure_bar", "max_pressure_milli_bar"),
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
cavern_row = entity.row_lookup(_CAVERN_SELECT, "h2n_caverns", "salt cavern")
require_live_cavern = entity.status_guard(
    cavern_row,
    "salt cavern",
    forbidden={"retired": ("cavern_retired", "is retired")},
)
require_active_cavern = entity.status_guard(
    cavern_row,
    "salt cavern",
    forbidden={"retired": ("cavern_retired", "is retired")},
    required=("active", "cavern_not_active", "; moves need an active cavern"),
)


def present_cavern(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CAVERN_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(quantity_grams), 0) FROM h2n_cavern_moves"
            "   WHERE cavern_id = ? AND kind = 'injection'"
            "   AND status IN ('confirmed','locked')) AS injected,"
            " (SELECT COALESCE(SUM(quantity_grams), 0) FROM h2n_cavern_moves"
            "   WHERE cavern_id = ? AND kind = 'withdrawal'"
            "   AND status IN ('confirmed','locked')) AS withdrawn,"
            " (SELECT COUNT(*) FROM h2n_cavern_moves WHERE cavern_id = ?"
            "   AND status = 'draft') AS draft_moves,"
            " (SELECT COUNT(*) FROM h2n_leaks WHERE cavern_id = ?"
            "   AND status != 'closed') AS open_leaks,"
            " (SELECT COUNT(*) FROM h2n_leaks WHERE cavern_id = ?"
            "   AND status != 'closed'"
            "   AND severity IN ('major','critical')) AS serious_leaks",
            (row["id"],) * 5,
        )
    )
    inventory = inventory_grams(store, row["id"])
    total_capacity = int(row["working_capacity_grams"]) + int(row["cushion_grams"])
    working = inventory - int(row["cushion_grams"])
    presented["total_capacity_grams"] = total_capacity
    presented["inventory_grams"] = inventory
    presented["inventory_kg"] = format_kg(inventory)
    presented["working_inventory_grams"] = working
    presented["working_inventory_kg"] = format_kg(working)
    presented["fill_bp"] = ratio_bp(inventory, total_capacity)
    presented["working_fill_bp"] = ratio_bp(working, int(row["working_capacity_grams"]))
    presented["headroom_grams"] = total_capacity - inventory
    presented["below_cushion"] = inventory < int(row["cushion_grams"])
    presented["injected_grams"] = int(totals["injected"])
    presented["withdrawn_grams"] = int(totals["withdrawn"])
    presented["draft_moves"] = int(totals["draft_moves"])
    presented["open_leaks"] = int(totals["open_leaks"])
    presented["serious_leaks"] = int(totals["serious_leaks"])
    return presented


get_cavern = entity.derived_presenter(cavern_row, present_cavern)
list_caverns = entity.presenting_lister(
    "list_caverns",
    _CAVERN_SELECT,
    _CAVERN_SPEC,
    "h2n_caverns.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("pipeline_code", "h2n_pipelines.code", validate.optional_code),
        ("status", "h2n_caverns.status", validate.choice_filter(CAVERN_STATUSES, "status")),
    ),
    get_cavern,
)


def add_cavern(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    pipeline_code: str | None,
    name: str,
    working_capacity_grams: int,
    cushion_grams: int,
    max_injection_grams_per_day: int,
    max_withdrawal_grams_per_day: int,
    min_pressure_milli_bar: int,
    max_pressure_milli_bar: int,
    depth_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(working_capacity_grams, "working_capacity")
    require_non_negative(cushion_grams, "cushion")
    require_positive(max_injection_grams_per_day, "max_injection")
    require_positive(max_withdrawal_grams_per_day, "max_withdrawal")
    require_positive(min_pressure_milli_bar, "min_pressure")
    require_positive(max_pressure_milli_bar, "max_pressure")
    if min_pressure_milli_bar >= max_pressure_milli_bar:
        raise errors.ValidationError(
            "min_pressure must be below max_pressure", code="pressure_window_inverted"
        )
    require_positive(depth_milli_m, "depth")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        pipeline = require_live_pipeline(store, pipeline_code) if pipeline_code else None
        return entity.create_row(
            store,
            actor,
            table="h2n_caverns",
            label="salt cavern",
            values={
                "code": code,
                "site_id": site["id"],
                "pipeline_id": pipeline["id"] if pipeline else None,
                "name": name,
                "working_capacity_grams": working_capacity_grams,
                "cushion_grams": cushion_grams,
                "max_injection_grams_per_day": max_injection_grams_per_day,
                "max_withdrawal_grams_per_day": max_withdrawal_grams_per_day,
                "min_pressure_milli_bar": min_pressure_milli_bar,
                "max_pressure_milli_bar": max_pressure_milli_bar,
                "depth_milli_m": depth_milli_m,
                "status": "draft",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="h2cavern.add",
            entity="h2n_cavern",
            detail=f"{name} at {site_code}",
            present_row=lambda s, c: get_cavern(s, c),
        )
