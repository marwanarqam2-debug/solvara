"""Bunkering terminals: where corridor vessels take green fuel.

Split from ``gcb_terminals`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``gcb_terminals``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store

FUEL_KINDS = ("methanol", "ammonia")
DELIVERY_MODES = ("shore_tank", "bunkering_barge", "truck_to_ship")
TERMINAL_STATUSES = ("draft", "active", "suspended", "retired")
TERMINAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Largest inventory each delivery mode credibly holds, milli-kg:
# a road tanker parcel is tens of tonnes, a barge thousands, a
# shore tank farm hundreds of thousands.
MAX_STORAGE_KG_MILLI = {
    "shore_tank": 1_000_000_000_000,
    "bunkering_barge": 20_000_000_000,
    "truck_to_ship": 200_000_000,
}
# Fastest rate each mode credibly pumps, milli-kg per minute:
# truck loading arms are slow, shore loading arms are not.
MAX_RATE_KG_MIN_MILLI = {
    "shore_tank": 5_000_000,
    "bunkering_barge": 2_000_000,
    "truck_to_ship": 250_000,
}
# Tightest carbon ceiling a terminal may promise per fuel,
# milli-g CO2e per MJ: below this no green parcel exists to
# bunker, so the promise would be fiction.
MIN_CARBON_CEILING_MILLI_G_MJ = {"methanol": 5_000, "ammonia": 2_000}
# Purity floor a terminal must demand per fuel, bp: ammonia for
# marine engines is near-pure; methanol tolerates more water.
MIN_PURITY_FLOOR_BP = {"methanol": 9_500, "ammonia": 9_900}

_SELECT = (
    "SELECT gcb_terminals.*, sites.code AS site_code"
    " FROM gcb_terminals"
    " JOIN sites ON sites.id = gcb_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "port_ref",
    "terminal_ref",
    "fuel_kind",
    "delivery_mode",
    "status",
    "commissioned_on",
    "storage_capacity_kg_milli",
    "max_rate_kg_min_milli",
    "max_carbon_milli_g_mj",
    "min_purity_bp",
    "max_draft_milli_m",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
terminal_row = entity.row_lookup(
    _SELECT, "gcb_terminals", "bunkering terminal", "gcb_terminal_not_found"
)


def require_range(label: str, value: int, low: int, high: int) -> None:
    """Shared numeric bound for the bunkering registers."""
    validate.require_range("gcb", label, value, low, high)


def storage_cap_kg_milli(delivery_mode: str) -> int:
    """Largest inventory the delivery mode credibly holds."""
    return MAX_STORAGE_KG_MILLI[
        validate.require_choice(delivery_mode, DELIVERY_MODES, "delivery_mode")
    ]


def rate_cap_kg_min_milli(delivery_mode: str) -> int:
    """Fastest rate the delivery mode credibly pumps."""
    return MAX_RATE_KG_MIN_MILLI[
        validate.require_choice(delivery_mode, DELIVERY_MODES, "delivery_mode")
    ]


def terminal_totals(store: Store, terminal_id: object) -> Row:
    """Child-record figures derived from parcel, call, check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM gcb_parcels"
            "   WHERE terminal_id = ? AND status = 'approved')"
            "   AS approved_parcels,"
            " (SELECT COUNT(*) FROM gcb_parcels"
            "   WHERE terminal_id = ? AND status <> 'rejected')"
            "   AS parcels,"
            " (SELECT COUNT(*) FROM gcb_calls"
            "   WHERE terminal_id = ? AND status <> 'void')"
            "   AS calls,"
            " (SELECT COUNT(*) FROM gcb_calls"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_calls,"
            " (SELECT COUNT(*) FROM gcb_calls"
            "   WHERE terminal_id = ? AND status = 'recorded')"
            "   AS unverified_calls,"
            " (SELECT COALESCE(SUM(delivered_kg_milli), 0)"
            "   FROM gcb_calls"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_delivered_kg_milli,"
            " (SELECT COALESCE(SUM(delivered_energy_mj_milli), 0)"
            "   FROM gcb_calls"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_energy_mj_milli,"
            " (SELECT COUNT(*) FROM gcb_calls"
            "   WHERE terminal_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_calls,"
            " (SELECT MAX(called_on) FROM gcb_calls"
            "   WHERE terminal_id = ? AND status <> 'void')"
            "   AS last_call_on,"
            " (SELECT COUNT(*) FROM gcb_safety_checks"
            "   WHERE terminal_id = ? AND status <> 'void')"
            "   AS safety_checks,"
            " (SELECT COUNT(*) FROM gcb_safety_checks"
            "   WHERE terminal_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM gcb_safety_checks"
            "   WHERE terminal_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (terminal_id,) * 12,
        )
    )


def present_terminal(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = terminal_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "approved_parcels",
            "parcels",
            "calls",
            "verified_calls",
            "unverified_calls",
            "verified_delivered_kg_milli",
            "verified_energy_mj_milli",
            "failed_calls",
            "safety_checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_call_on"] = totals["last_call_on"]
    presented["unverified_count"] = int(totals["unverified_calls"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_terminal = entity.derived_presenter(terminal_row, present_terminal)
