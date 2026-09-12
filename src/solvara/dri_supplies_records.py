"""Hydrogen supply trains: the gas a shaft is fed with.

Split from ``dri_supplies`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``dri_supplies``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

SOURCE_KINDS = ("electrolyser", "pipeline", "storage", "blend")
SUPPLY_STATUSES = ("draft", "active", "suspended", "retired")
SUPPLY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Purity floor each source kind must meet, basis points.
MIN_PURITY_BP = {
    "electrolyser": 9_900,
    "storage": 9_500,
    "pipeline": 9_000,
    "blend": 8_000,
}
# Purity classes, best first: (class, minimum purity bp).
PURITY_CLASSES: tuple[tuple[str, int], ...] = (
    ("ultra", 9_950),
    ("high", 9_500),
    ("standard", 9_000),
    ("low", 0),
)

_SELECT = (
    "SELECT dri_supplies.*, sites.code AS site_code"
    " FROM dri_supplies"
    " JOIN sites ON sites.id = dri_supplies.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "supply_ref",
    "source_kind",
    "status",
    "commissioned_on",
    "capacity_nm3_day",
    "purity_bp",
    "min_delivery_pressure_milli_bar",
    entity.milli_field("min_delivery_pressure_bar", "min_delivery_pressure_milli_bar"),
    "min_reserve_hours",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
supply_row = entity.row_lookup(_SELECT, "dri_supplies", "hydrogen supply", "dri_supply_not_found")


def purity_floor_bp(source_kind: str) -> int:
    """Purity floor a source kind must meet, in basis points."""
    return MIN_PURITY_BP[validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")]


def purity_class(purity_bp: int) -> str:
    """Ultra/high/standard/low class of a purity figure."""
    for name, floor in PURITY_CLASSES:
        if purity_bp >= floor:
            return name
    return "low"  # pragma: no cover - the low floor is zero


def reserve_nm3(capacity_nm3_day: int, min_reserve_hours: int) -> int:
    """Reserve volume the train must hold, normal cubic metres."""
    return capacity_nm3_day * min_reserve_hours // 24


def hourly_capacity_nm3(capacity_nm3_day: int) -> int:
    """Mean hourly delivery at full daily capacity."""
    return capacity_nm3_day // 24


def supply_totals(store: Store, supply_id: object) -> Row:
    """Child-record figures derived from lot and safety rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE supply_id = ? AND status <> 'void') AS lots,"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE supply_id = ? AND status = 'verified')"
            "   AS verified_lots,"
            " (SELECT COUNT(*) FROM dri_lots"
            "   WHERE supply_id = ? AND status = 'recorded')"
            "   AS unverified_lots,"
            " (SELECT COALESCE(SUM(h2_consumed_nm3), 0)"
            "   FROM dri_lots"
            "   WHERE supply_id = ? AND status = 'verified')"
            "   AS verified_h2_nm3,"
            " (SELECT COALESCE(MAX(h2_consumed_nm3), 0)"
            "   FROM dri_lots"
            "   WHERE supply_id = ? AND status <> 'void')"
            "   AS largest_lot_h2_nm3,"
            " (SELECT COALESCE(AVG(metallization_bp), 0)"
            "   FROM dri_lots"
            "   WHERE supply_id = ? AND status = 'verified')"
            "   AS mean_metallization_bp,"
            " (SELECT COUNT(*) FROM dri_safety_checks"
            "   WHERE supply_id = ? AND status <> 'void')"
            "   AS safety_checks,"
            " (SELECT COUNT(*) FROM dri_safety_checks"
            "   WHERE supply_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (supply_id,) * 8,
        )
    )


def present_supply(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = supply_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "lots",
            "verified_lots",
            "unverified_lots",
            "verified_h2_nm3",
            "largest_lot_h2_nm3",
            "safety_checks",
            "failed_checks",
        )
    )
    presented["mean_metallization_bp"] = float(totals["mean_metallization_bp"])
    presented["purity_class"] = purity_class(int(row["purity_bp"]))
    presented["purity_headroom_bp"] = int(row["purity_bp"]) - purity_floor_bp(
        str(row["source_kind"])
    )
    presented["reserve_nm3"] = reserve_nm3(
        int(row["capacity_nm3_day"]), int(row["min_reserve_hours"])
    )
    presented["hourly_capacity_nm3"] = hourly_capacity_nm3(int(row["capacity_nm3_day"]))
    presented["largest_lot_bp"] = ratio_bp(
        int(totals["largest_lot_h2_nm3"]), int(row["capacity_nm3_day"])
    )
    return presented
