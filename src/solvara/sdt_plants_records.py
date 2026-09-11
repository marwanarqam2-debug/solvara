"""Solar thermal district plants: the scheme envelope itself.

Split from ``sdt_plants`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``sdt_plants``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div, ratio_bp

PLANT_STATUSES = ("draft", "approved", "operating", "suspended", "retired")
PLANT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("operating", "retired"),
    "operating": ("suspended", "retired"),
    "suspended": ("operating", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "approved", "operating", "suspended")
STORAGE_MEDIA = ("pit", "tank", "borehole", "phase_change")
HOURS_PER_YEAR = 8760
MIN_SUPPLY_DELTA_TENTHS = 100
MAX_TARGET_SOLAR_BP = 9500

_SELECT = (
    "SELECT sdt_plants.*, sites.code AS site_code,"
    " sites.status AS site_status FROM sdt_plants"
    " JOIN sites ON sites.id = sdt_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "network_ref",
    "design_supply_tenths_c",
    entity.tenths_field("design_supply_c", "design_supply_tenths_c"),
    "design_return_tenths_c",
    entity.tenths_field("design_return_c", "design_return_tenths_c"),
    "peak_demand_w",
    entity.kw_field("peak_demand_kw", "peak_demand_w"),
    "annual_demand_wh",
    entity.kwh_field("annual_demand_kwh", "annual_demand_wh"),
    "target_solar_fraction_bp",
    entity.bp_field("target_solar_fraction_percent", "target_solar_fraction_bp"),
    "storage_medium",
    "storage_capacity_wh",
    entity.kwh_field("storage_capacity_kwh", "storage_capacity_wh"),
    "backup_capacity_w",
    entity.kw_field("backup_capacity_kw", "backup_capacity_w"),
    "starts_on",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
plant_row = entity.row_lookup(
    _SELECT, "sdt_plants", "solar thermal district plant", "sdt_plant_not_found"
)


def field_totals(store: Store, plant_id: object) -> Row:
    """Collector counts, aperture and rating from live rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(status <> 'void'), 0) AS collectors,"
            " COALESCE(SUM(status = 'operating'), 0)"
            "   AS operating_collectors,"
            " COALESCE(SUM(status = 'maintenance'), 0)"
            "   AS maintenance_collectors,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN aperture_milli_m2 END), 0) AS aperture_milli_m2,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN rated_w END), 0) AS collector_rated_w,"
            " COALESCE(SUM(CASE WHEN status = 'operating'"
            "   THEN rated_w END), 0) AS operating_rated_w"
            " FROM sdt_collectors WHERE plant_id = ?",
            (plant_id,),
        )
    )


def present_plant(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    field = field_totals(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM sdt_days WHERE plant_id = ?"
            "   AND status = 'verified') AS verified_days,"
            " (SELECT COUNT(*) FROM sdt_days WHERE plant_id = ?"
            "   AND status = 'recorded') AS unverified_days,"
            " (SELECT COALESCE(SUM(solar_heat_wh), 0) FROM sdt_days"
            "   WHERE plant_id = ? AND status = 'verified')"
            "   AS verified_solar_wh,"
            " (SELECT COALESCE(SUM(backup_heat_wh), 0) FROM sdt_days"
            "   WHERE plant_id = ? AND status = 'verified')"
            "   AS verified_backup_wh,"
            " (SELECT COALESCE(SUM(delivered_wh), 0) FROM sdt_days"
            "   WHERE plant_id = ? AND status = 'verified')"
            "   AS verified_delivered_wh,"
            " (SELECT COUNT(*) FROM sdt_checks WHERE plant_id = ?"
            "   AND status = 'recorded') AS unverified_checks,"
            " (SELECT COUNT(*) FROM sdt_checks WHERE plant_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_checks",
            (row["id"],) * 7,
        )
    )
    presented.update(
        entity.int_totals(
            field,
            "collectors",
            "operating_collectors",
            "maintenance_collectors",
            "aperture_milli_m2",
            "collector_rated_w",
            "operating_rated_w",
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "verified_days",
            "unverified_days",
            "verified_solar_wh",
            "verified_backup_wh",
            "verified_delivered_wh",
            "unverified_checks",
            "failed_checks",
        )
    )
    peak_w = int(row["peak_demand_w"])
    annual_wh = int(row["annual_demand_wh"])
    target_bp = int(row["target_solar_fraction_bp"])
    solar_wh = int(counts["verified_solar_wh"])
    backup_wh = int(counts["verified_backup_wh"])
    presented["design_delta_tenths_c"] = int(row["design_supply_tenths_c"]) - int(
        row["design_return_tenths_c"]
    )
    presented["target_solar_wh"] = half_up_div(annual_wh * target_bp, 10_000)
    presented["load_factor_bp"] = ratio_bp(annual_wh, peak_w * HOURS_PER_YEAR)
    presented["collector_cover_bp"] = ratio_bp(int(field["collector_rated_w"]), peak_w)
    presented["backup_cover_bp"] = ratio_bp(int(row["backup_capacity_w"]), peak_w)
    presented["storage_hours_at_peak"] = int(row["storage_capacity_wh"]) // peak_w
    presented["achieved_solar_fraction_bp"] = ratio_bp(solar_wh, solar_wh + backup_wh)
    presented["solar_fraction_gap_bp"] = (
        None
        if solar_wh + backup_wh == 0
        else int(presented["achieved_solar_fraction_bp"]) - target_bp
    )
    return presented


get_plant = entity.derived_presenter(plant_row, present_plant)
