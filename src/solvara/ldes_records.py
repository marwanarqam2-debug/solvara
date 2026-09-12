"""Long-duration energy storage units and inventory readings.

Split from ``ldes`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ldes``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div

KINDS = ("thermal", "compressed_air", "gravity", "liquid_air", "pumped_hydro", "other")
MEDIUMS = (
    "molten_salt",
    "steam",
    "rock",
    "compressed_air",
    "liquid_air",
    "water",
    "raised_mass",
    "other",
)
STATUSES = ("planned", "commissioning", "operating", "maintenance", "suspended", "retired")

# Which storage medium each plant kind can physically hold.
KIND_MEDIUMS: dict[str, tuple[str, ...]] = {
    "thermal": ("molten_salt", "steam", "rock"),
    "compressed_air": ("compressed_air",),
    "gravity": ("raised_mass", "water"),
    "liquid_air": ("liquid_air",),
    "pumped_hydro": ("water",),
    "other": MEDIUMS,
}
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("commissioning", "retired"),
    "commissioning": ("operating", "suspended", "retired"),
    "operating": ("maintenance", "suspended", "retired"),
    "maintenance": ("operating", "suspended", "retired"),
    "suspended": ("commissioning", "operating", "maintenance", "retired"),
    "retired": (),
}
# A book-versus-measured variance beyond this share of capacity is
# an inventory event, not gauge noise, and needs an explanation.
VARIANCE_TOLERANCE_BP = 200

_SELECT = (
    "SELECT ldes_units.*, sites.code AS site_code FROM ldes_units"
    " JOIN sites ON sites.id = ldes_units.site_id"
)


def soc_bp(stored_wh: int, capacity_wh: int) -> int:
    """State of charge in basis points, half-up, from exact inventory."""
    return half_up_div(stored_wh * 10_000, capacity_wh)


def round_trip_bp(unit: Row) -> int:
    """Nameplate round-trip efficiency: charge and discharge combined."""
    return half_up_div(
        int(unit["charge_efficiency_bp"]) * int(unit["discharge_efficiency_bp"]), 10_000
    )


def degraded_bp(unit: Row) -> int:
    """Capacity lost against nameplate, in basis points."""
    return 10_000 - half_up_div(
        int(unit["current_capacity_wh"]) * 10_000, int(unit["nameplate_capacity_wh"])
    )


def _derived(row: Row) -> dict[str, object]:
    stored, capacity = int(row["stored_wh"]), int(row["current_capacity_wh"])
    return {
        "soc_bp": soc_bp(stored, capacity),
        "headroom_wh": half_up_div(int(row["max_soc_bp"]) * capacity, 10_000) - stored,
        "available_wh": stored - half_up_div(int(row["min_soc_bp"]) * capacity, 10_000),
        "duration_milli_hours": half_up_div(capacity * 1_000, int(row["discharge_power_w"])),
        "round_trip_bp": round_trip_bp(row),
        "degraded_bp": degraded_bp(row),
    }


_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "kind",
    "medium",
    "status",
    "charge_power_w",
    entity.kw_field("charge_power_kw", "charge_power_w"),
    "discharge_power_w",
    entity.kw_field("discharge_power_kw", "discharge_power_w"),
    "nameplate_capacity_wh",
    entity.kwh_field("nameplate_capacity_kwh", "nameplate_capacity_wh"),
    "current_capacity_wh",
    entity.kwh_field("current_capacity_kwh", "current_capacity_wh"),
    "stored_wh",
    entity.kwh_field("stored_kwh", "stored_wh"),
    "min_soc_bp",
    entity.bp_field("min_soc", "min_soc_bp"),
    "max_soc_bp",
    entity.bp_field("max_soc", "max_soc_bp"),
    "charge_efficiency_bp",
    entity.bp_field("charge_efficiency", "charge_efficiency_bp"),
    "discharge_efficiency_bp",
    entity.bp_field("discharge_efficiency", "discharge_efficiency_bp"),
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_SELECT, "ldes_units", "ldes unit")


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented.update(_derived(row))
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ldes_cycles WHERE unit_id = ?"
            "   AND status IN ('scheduled','active')) AS live_cycles,"
            " (SELECT COUNT(*) FROM ldes_contracts WHERE unit_id = ?"
            "   AND status = 'active') AS active_contracts,"
            " (SELECT COALESCE(SUM(contracted_power_w), 0)"
            "   FROM ldes_contracts WHERE unit_id = ?"
            "   AND status = 'active') AS contracted_power_w,"
            " (SELECT COUNT(*) FROM ldes_augmentations WHERE unit_id = ?"
            "   AND status IN ('planned','approved','in_progress'))"
            "   AS open_augmentations,"
            " (SELECT MAX(read_at) FROM ldes_readings WHERE unit_id = ?"
            "   AND status = 'verified') AS latest_verified_reading_at",
            (row["id"],) * 5,
        )
    )
    presented.update(
        entity.int_totals(
            totals, "live_cycles", "active_contracts", "contracted_power_w", "open_augmentations"
        )
    )
    presented["latest_verified_reading_at"] = totals["latest_verified_reading_at"]
    presented["uncontracted_power_w"] = int(row["discharge_power_w"]) - int(
        totals["contracted_power_w"]
    )
    return presented


get_unit = entity.derived_presenter(unit_row, present_unit)
list_units = entity.presenting_lister(
    "list_units",
    _SELECT,
    _SPEC,
    "ldes_units.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "ldes_units.status", validate.choice_filter(STATUSES, "status")),
        ("kind", "ldes_units.kind", validate.choice_filter(KINDS, "kind")),
        ("medium", "ldes_units.medium", validate.choice_filter(MEDIUMS, "medium")),
    ),
    get_unit,
)
