"""Pumped-hydro caverns: the underground water inventory itself.

Split from ``phc_caverns`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``phc_caverns``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    ceil_div,
    half_up_div,
    ratio_bp,
)

GEOLOGIES = ("granite", "basalt", "salt", "limestone", "sandstone", "shale")
CAVERN_STATUSES = ("draft", "active", "suspended", "retired")
CAVERN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "suspended", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
# Signed inventory effect of each movement kind on the cavern.
MOVEMENT_SIGNS = {"pump": -1, "generate": 1, "makeup": 1, "drain": -1}

_SELECT = (
    "SELECT phc_caverns.*, sites.code AS site_code FROM phc_caverns"
    " JOIN sites ON sites.id = phc_caverns.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "geology",
    "head_milli_m",
    entity.milli_field("head_m", "head_milli_m"),
    "usable_volume_m3",
    "dead_volume_m3",
    "initial_volume_m3",
    "min_level_bp",
    entity.bp_field("min_level_percent", "min_level_bp"),
    "max_level_bp",
    entity.bp_field("max_level_percent", "max_level_bp"),
    "max_flow_milli_m3s",
    entity.milli_field("max_flow_m3s", "max_flow_milli_m3s"),
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "seepage_limit_milli_m3_day",
    entity.milli_field("seepage_limit_m3_day", "seepage_limit_milli_m3_day"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
cavern_row = entity.row_lookup(
    _SELECT, "phc_caverns", "pumped hydro cavern", "phc_cavern_not_found"
)


def potential_wh(volume_m3: int, head_milli_m: int) -> int:
    """Gravitational potential of a volume under a head, in Wh.

    Water at 1000 kg/m3: Wh = 1000 * 9.81 * V * H / 3600, with H
    in metres; the milli-metre head folds into the constant.
    """
    return half_up_div(volume_m3 * head_milli_m * 2725, 1_000_000)


def level_bounds(row: Row) -> tuple[int, int]:
    """Operating inventory band in m3: floor/ceiling never widen it."""
    usable = int(row["usable_volume_m3"])
    low = ceil_div(usable * int(row["min_level_bp"]), 10_000)
    high = usable * int(row["max_level_bp"]) // 10_000
    return low, high


def current_volume_m3(store: Store, row: Row) -> int:
    """Initial inventory moved only by confirmed movements."""
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(CASE WHEN phc_movements.kind IN"
            " ('generate','makeup') THEN phc_movements.volume_m3"
            " ELSE -phc_movements.volume_m3 END), 0) AS signed_m3"
            " FROM phc_movements"
            " JOIN phc_units ON phc_units.id = phc_movements.unit_id"
            " WHERE phc_units.cavern_id = ?"
            " AND phc_movements.status = 'confirmed'",
            (row["id"],),
        )
    )
    return int(row["initial_volume_m3"]) + int(totals["signed_m3"])


def present_cavern(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    usable = int(row["usable_volume_m3"])
    low, high = level_bounds(row)
    current = current_volume_m3(store, row)
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM phc_units WHERE cavern_id = ?"
            "   AND status <> 'retired') AS units,"
            " (SELECT COUNT(*) FROM phc_units WHERE cavern_id = ?"
            "   AND status = 'active') AS active_units,"
            " (SELECT COALESCE(SUM(max_flow_milli_m3s), 0)"
            "   FROM phc_units WHERE cavern_id = ?"
            "   AND status = 'active') AS active_flow_milli_m3s,"
            " (SELECT COUNT(*) FROM phc_movements"
            "   JOIN phc_units ON phc_units.id = phc_movements.unit_id"
            "   WHERE phc_units.cavern_id = ?"
            "   AND phc_movements.status = 'planned') AS planned_movements,"
            " (SELECT COUNT(*) FROM phc_inspections"
            "   WHERE cavern_id = ? AND status = 'recorded')"
            "   AS unverified_inspections",
            (row["id"],) * 5,
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "units",
            "active_units",
            "active_flow_milli_m3s",
            "planned_movements",
            "unverified_inspections",
        )
    )
    presented["total_volume_m3"] = usable + int(row["dead_volume_m3"])
    presented["operating_volume_m3"] = high - low
    presented["min_volume_m3"] = low
    presented["max_volume_m3"] = high
    presented["current_volume_m3"] = current
    presented["fill_bp"] = ratio_bp(current, usable)
    presented["within_band"] = low <= current <= high
    presented["headroom_m3"] = high - current
    presented["available_m3"] = current - low
    presented["potential_wh"] = potential_wh(current, int(row["head_milli_m"]))
    presented["operating_potential_wh"] = potential_wh(high - low, int(row["head_milli_m"]))
    presented["hydrostatic_kpa"] = half_up_div(int(row["depth_milli_m"]) * 981, 100_000)
    presented["fill_milli_hours"] = half_up_div(
        usable * 1_000_000, int(row["max_flow_milli_m3s"]) * 3600
    )
    return presented
