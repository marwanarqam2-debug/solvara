"""Kiln lines: the electrified cement kilns themselves.

Split from ``gck_lines`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``gck_lines``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div

KILN_KINDS = ("rotary", "shaft", "fluidised_bed")
HEATING_KINDS = ("plasma", "induction", "resistive", "microwave")
LINE_STATUSES = ("draft", "active", "suspended", "retired")
LINE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Highest burning temperature each heating kind credibly holds.
MAX_BURNING_TEMP_MILLI_C = {
    "plasma": 1_650_000,
    "induction": 1_550_000,
    "resistive": 1_500_000,
    "microwave": 1_450_000,
}
# Clinkering needs roughly 1450 C material temperature; a line
# that cannot hold 1350 C is a calciner, not a kiln line.
MIN_BURNING_TEMP_MILLI_C = 1_350_000
# Specific electric energy at rated output above 1500 kWh per
# tonne of clinker is not a credible nameplate.
MAX_SPECIFIC_KWH_T_MILLI = 1_500_000

_SELECT = (
    "SELECT gck_kiln_lines.*, sites.code AS site_code"
    " FROM gck_kiln_lines"
    " JOIN sites ON sites.id = gck_kiln_lines.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "plant_ref",
    "line_ref",
    "kiln_kind",
    "heating_kind",
    "status",
    "commissioned_on",
    "rated_clinker_tpd",
    "rated_power_kw",
    "max_burning_temp_milli_c",
    entity.milli_field("max_burning_temp_c", "max_burning_temp_milli_c"),
    "min_electric_share_bp",
    entity.bp_field("min_electric_share_percent", "min_electric_share_bp"),
    "max_carbon_milli_kg_t",
    entity.milli_field("max_carbon_kg_t", "max_carbon_milli_kg_t"),
    "design_life_years",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
line_row = entity.row_lookup(_SELECT, "gck_kiln_lines", "kiln line", "gck_line_not_found")
require_range = validate.range_checker("gck")


def specific_kwh_t_milli(rated_power_kw: int, rated_clinker_tpd: int) -> int:
    """Rated electric energy per tonne of clinker, milli-kWh/t.

    A day at rated power is ``power * 24`` kWh spread over the
    rated tonnes per day.
    """
    return half_up_div(rated_power_kw * 24_000, rated_clinker_tpd)


def burning_ceiling_milli_c(heating_kind: str) -> int:
    """Highest burning temperature the heating kind holds."""
    return MAX_BURNING_TEMP_MILLI_C[
        validate.require_choice(heating_kind, HEATING_KINDS, "heating_kind")
    ]


def line_totals(store: Store, line_id: object) -> Row:
    """Child-record figures derived from lot, batch and check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM gck_fuel_lots"
            "   WHERE line_id = ? AND status = 'active')"
            "   AS active_fuel_lots,"
            " (SELECT COUNT(*) FROM gck_clinker_batches"
            "   WHERE line_id = ? AND status <> 'void') AS batches,"
            " (SELECT COUNT(*) FROM gck_clinker_batches"
            "   WHERE line_id = ? AND status = 'verified')"
            "   AS verified_batches,"
            " (SELECT COUNT(*) FROM gck_clinker_batches"
            "   WHERE line_id = ? AND status = 'recorded')"
            "   AS unverified_batches,"
            " (SELECT COALESCE(SUM(clinker_kg_milli), 0)"
            "   FROM gck_clinker_batches"
            "   WHERE line_id = ? AND status = 'verified')"
            "   AS verified_clinker_kg_milli,"
            " (SELECT COALESCE(SUM(total_co2_kg_milli), 0)"
            "   FROM gck_clinker_batches"
            "   WHERE line_id = ? AND status = 'verified')"
            "   AS verified_co2_kg_milli,"
            " (SELECT COUNT(*) FROM gck_clinker_batches"
            "   WHERE line_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_batches,"
            " (SELECT MAX(produced_on) FROM gck_clinker_batches"
            "   WHERE line_id = ? AND status <> 'void')"
            "   AS last_batch_on,"
            " (SELECT COUNT(*) FROM gck_emissions_checks"
            "   WHERE line_id = ? AND status <> 'void')"
            "   AS emissions_checks,"
            " (SELECT COUNT(*) FROM gck_emissions_checks"
            "   WHERE line_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM gck_emissions_checks"
            "   WHERE line_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (line_id,) * 11,
        )
    )


def present_line(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = line_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "active_fuel_lots",
            "batches",
            "verified_batches",
            "unverified_batches",
            "verified_clinker_kg_milli",
            "verified_co2_kg_milli",
            "failed_batches",
            "emissions_checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_batch_on"] = totals["last_batch_on"]
    presented["specific_kwh_t_milli"] = specific_kwh_t_milli(
        int(row["rated_power_kw"]), int(row["rated_clinker_tpd"])
    )
    clinker = int(totals["verified_clinker_kg_milli"])
    co2 = int(totals["verified_co2_kg_milli"])
    presented["mean_carbon_milli_kg_t"] = half_up_div(co2 * 1_000_000, clinker) if clinker else None
    presented["unverified_count"] = int(totals["unverified_batches"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_line = entity.derived_presenter(line_row, present_line)
