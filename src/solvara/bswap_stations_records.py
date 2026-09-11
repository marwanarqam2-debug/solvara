"""Swap stations: where a depleted pack becomes a charged one.

Split from ``bswap_stations`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``bswap_stations``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store

VEHICLE_KINDS = ("passenger_car", "van", "truck")
SWAP_MODES = ("robotic", "drive_through", "manual_assist")
STATION_STATUSES = ("draft", "active", "suspended", "retired")
STATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Most bays each mode credibly runs on one forecourt.
MAX_BAYS = {"robotic": 8, "drive_through": 4, "manual_assist": 2}
# Most charged packs each mode's rack credibly holds.
MAX_PACK_SLOTS = {"robotic": 64, "drive_through": 32, "manual_assist": 16}
# Fastest turnaround each mode may promise, seconds: a crew
# guiding a lift does not beat the robot, whatever the brochure.
MIN_TURNAROUND_SECONDS = {"robotic": 120, "drive_through": 180, "manual_assist": 600}
# Ready-pack charge floor a station must demand per vehicle, bp:
# a truck leaving short strands freight, not just a driver.
MIN_READY_SOC_FLOOR_BP = {"passenger_car": 8_000, "van": 8_500, "truck": 9_000}
# Pack health floor a station must demand per vehicle, bp.
MIN_HEALTH_FLOOR_BP = {"passenger_car": 8_000, "van": 8_200, "truck": 8_500}

require_range = validate.range_checker("bswap")

_SELECT = (
    "SELECT bswap_stations.*, sites.code AS site_code"
    " FROM bswap_stations"
    " JOIN sites ON sites.id = bswap_stations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "network_ref",
    "station_ref",
    "vehicle_kind",
    "swap_mode",
    "status",
    "commissioned_on",
    "bay_count",
    "pack_slots",
    "max_turnaround_seconds",
    "min_ready_soc_bp",
    "min_pack_health_bp",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
station_row = entity.row_lookup(
    _SELECT, "bswap_stations", "swap station", "bswap_station_not_found"
)


def bay_cap(swap_mode: str) -> int:
    """Most bays the swap mode credibly runs."""
    return MAX_BAYS[validate.require_choice(swap_mode, SWAP_MODES, "swap_mode")]


def pack_slot_cap(swap_mode: str) -> int:
    """Most charged packs the mode's rack credibly holds."""
    return MAX_PACK_SLOTS[validate.require_choice(swap_mode, SWAP_MODES, "swap_mode")]


def turnaround_floor_seconds(swap_mode: str) -> int:
    """Fastest turnaround the mode may credibly promise."""
    return MIN_TURNAROUND_SECONDS[validate.require_choice(swap_mode, SWAP_MODES, "swap_mode")]


def station_totals(store: Store, station_id: object) -> Row:
    """Child-record figures derived from lot, swap, check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM bswap_pack_lots"
            "   WHERE station_id = ? AND status = 'approved')"
            "   AS approved_lots,"
            " (SELECT COUNT(*) FROM bswap_pack_lots"
            "   WHERE station_id = ? AND status <> 'rejected')"
            "   AS lots,"
            " (SELECT COUNT(*) FROM bswap_swaps"
            "   WHERE station_id = ? AND status <> 'void')"
            "   AS swaps,"
            " (SELECT COUNT(*) FROM bswap_swaps"
            "   WHERE station_id = ? AND status = 'verified')"
            "   AS verified_swaps,"
            " (SELECT COUNT(*) FROM bswap_swaps"
            "   WHERE station_id = ? AND status = 'recorded')"
            "   AS unverified_swaps,"
            " (SELECT COALESCE(SUM(energy_kwh_milli), 0)"
            "   FROM bswap_swaps"
            "   WHERE station_id = ? AND status = 'verified')"
            "   AS verified_energy_kwh_milli,"
            " (SELECT COUNT(*) FROM bswap_swaps"
            "   WHERE station_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_swaps,"
            " (SELECT MAX(swapped_on) FROM bswap_swaps"
            "   WHERE station_id = ? AND status <> 'void')"
            "   AS last_swap_on,"
            " (SELECT COUNT(*) FROM bswap_checks"
            "   WHERE station_id = ? AND status <> 'void')"
            "   AS checks,"
            " (SELECT COUNT(*) FROM bswap_checks"
            "   WHERE station_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM bswap_checks"
            "   WHERE station_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (station_id,) * 11,
        )
    )


def present_station(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = station_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "approved_lots",
            "lots",
            "swaps",
            "verified_swaps",
            "unverified_swaps",
            "verified_energy_kwh_milli",
            "failed_swaps",
            "checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_swap_on"] = totals["last_swap_on"]
    presented["unverified_count"] = int(totals["unverified_swaps"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_station = entity.derived_presenter(station_row, present_station)
list_stations = entity.presenting_lister(
    "list_stations",
    _SELECT,
    _SPEC,
    "bswap_stations.network_ref, bswap_stations.station_ref, bswap_stations.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "vehicle_kind",
            "bswap_stations.vehicle_kind",
            validate.choice_filter(VEHICLE_KINDS, "vehicle_kind"),
        ),
        (
            "swap_mode",
            "bswap_stations.swap_mode",
            validate.choice_filter(SWAP_MODES, "swap_mode"),
        ),
        (
            "status",
            "bswap_stations.status",
            validate.choice_filter(STATION_STATUSES, "status"),
        ),
        ("network_ref", "bswap_stations.network_ref", validate.optional_code),
    ),
    get_station,
)
