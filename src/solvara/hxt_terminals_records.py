"""Green hydrogen export terminals: the export envelope itself.

Split from ``hxt_terminals`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``hxt_terminals``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

TERMINAL_STATUSES = ("draft", "approved", "operating", "suspended", "retired")
TERMINAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("operating", "retired"),
    "operating": ("suspended", "retired"),
    "suspended": ("operating", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "approved", "operating", "suspended")
PRODUCTS = ("liquid_hydrogen", "ammonia", "lohc")
DAYS_PER_YEAR = 365
MIN_STORAGE_DAYS = 7
MIN_CONVERSION_COVER_BP = 8000
MAX_BOILOFF_LIMIT_BP = 500

_SELECT = (
    "SELECT hxt_terminals.*, sites.code AS site_code,"
    " sites.status AS site_status FROM hxt_terminals"
    " JOIN sites ON sites.id = hxt_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "product",
    "berth_ref",
    "design_throughput_g_day",
    entity.tonnes_field("design_throughput_tonnes_day", "design_throughput_g_day"),
    "annual_export_cap_g",
    entity.tonnes_field("annual_export_cap_tonnes", "annual_export_cap_g"),
    "conversion_capacity_g_day",
    entity.tonnes_field("conversion_capacity_tonnes_day", "conversion_capacity_g_day"),
    "storage_capacity_g",
    entity.tonnes_field("storage_capacity_tonnes", "storage_capacity_g"),
    "boiloff_limit_bp",
    entity.bp_field("boiloff_limit_percent", "boiloff_limit_bp"),
    "starts_on",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
terminal_row = entity.row_lookup(
    _SELECT, "hxt_terminals", "hydrogen export terminal", "hxt_terminal_not_found"
)


def tank_totals(store: Store, terminal_id: object) -> Row:
    """Tank counts and usable capacity from live rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(status <> 'void'), 0) AS tanks,"
            " COALESCE(SUM(status = 'operating'), 0)"
            "   AS operating_tanks,"
            " COALESCE(SUM(status = 'maintenance'), 0)"
            "   AS maintenance_tanks,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN capacity_g END), 0) AS tank_capacity_g,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN capacity_g - heel_g END), 0) AS usable_g,"
            " COALESCE(SUM(CASE WHEN status = 'operating'"
            "   THEN capacity_g - heel_g END), 0) AS operating_usable_g"
            " FROM hxt_tanks WHERE terminal_id = ?",
            (terminal_id,),
        )
    )


def present_terminal(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    tanks = tank_totals(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM hxt_loadings WHERE terminal_id = ?"
            "   AND status = 'verified') AS verified_loadings,"
            " (SELECT COUNT(*) FROM hxt_loadings WHERE terminal_id = ?"
            "   AND status = 'recorded') AS unverified_loadings,"
            " (SELECT COALESCE(SUM(loaded_g), 0) FROM hxt_loadings"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_loaded_g,"
            " (SELECT COALESCE(SUM(boiloff_g), 0) FROM hxt_loadings"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_boiloff_g,"
            " (SELECT COUNT(*) FROM hxt_checks WHERE terminal_id = ?"
            "   AND status = 'recorded') AS unverified_checks,"
            " (SELECT COUNT(*) FROM hxt_checks WHERE terminal_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_checks",
            (row["id"],) * 6,
        )
    )
    presented.update(
        entity.int_totals(
            tanks,
            "tanks",
            "operating_tanks",
            "maintenance_tanks",
            "tank_capacity_g",
            "usable_g",
            "operating_usable_g",
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "verified_loadings",
            "unverified_loadings",
            "verified_loaded_g",
            "verified_boiloff_g",
            "unverified_checks",
            "failed_checks",
        )
    )
    throughput = int(row["design_throughput_g_day"])
    usable = int(tanks["usable_g"])
    loaded = int(counts["verified_loaded_g"])
    boiloff = int(counts["verified_boiloff_g"])
    presented["storage_days_milli"] = usable * 1000 // throughput
    presented["design_storage_days_milli"] = int(row["storage_capacity_g"]) * 1000 // throughput
    presented["tank_cover_bp"] = ratio_bp(
        int(tanks["tank_capacity_g"]), int(row["storage_capacity_g"])
    )
    presented["conversion_cover_bp"] = ratio_bp(int(row["conversion_capacity_g_day"]), throughput)
    presented["cap_utilisation_bp"] = ratio_bp(loaded, int(row["annual_export_cap_g"]))
    presented["cap_headroom_g"] = int(row["annual_export_cap_g"]) - loaded
    presented["boiloff_share_bp"] = ratio_bp(boiloff, loaded + boiloff)
    return presented


get_terminal = entity.derived_presenter(terminal_row, present_terminal)
