"""SMR reactor modules and their operating licences.

Split from ``smr_modules`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``smr_modules``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import today_iso
from solvara.units import ratio_bp, require_positive

TECHNOLOGIES = ("pwr", "bwr", "msr", "htgr", "sfr", "lfr")
MODULE_STATUSES = ("planned", "commissioning", "operating", "shutdown", "retired")
MODULE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("commissioning", "retired"),
    "commissioning": ("operating", "shutdown", "retired"),
    "operating": ("shutdown",),
    "shutdown": ("operating", "retired"),
    "retired": (),
}
LICENCE_KINDS = ("operating", "fuel_handling", "waste_storage", "decommissioning")
LICENCE_STATUSES = ("draft", "active", "suspended", "expired", "revoked")
LICENCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "revoked"),
    "active": ("suspended", "expired", "revoked"),
    "suspended": ("active", "expired", "revoked"),
    "expired": (),
    "revoked": (),
}

_MODULE_SELECT = (
    "SELECT smr_modules.*, sites.code AS site_code,"
    " sites.status AS site_status FROM smr_modules"
    " JOIN sites ON sites.id = smr_modules.site_id"
)
_MODULE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "technology",
    "thermal_power_w",
    entity.kw_field("thermal_power_kw", "thermal_power_w"),
    "electric_power_w",
    entity.kw_field("electric_power_kw", "electric_power_w"),
    "design_life_years",
    "refuel_interval_days",
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
module_row = entity.row_lookup(_MODULE_SELECT, "smr_modules", "reactor module")
require_live_module = entity.status_guard(
    module_row,
    "reactor module",
    forbidden={"retired": ("module_retired", "is retired")},
)


def present_module(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MODULE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM smr_cores WHERE module_id = ?"
            "   AND status != 'discharged') AS live_cores,"
            " (SELECT COUNT(*) FROM smr_fuel_assemblies WHERE module_id = ?"
            "   AND status = 'in_core') AS in_core,"
            " (SELECT COUNT(*) FROM smr_fuel_assemblies WHERE module_id = ?"
            "   AND status = 'fresh') AS fresh,"
            " (SELECT COUNT(*) FROM smr_licences WHERE module_id = ?"
            "   AND status = 'active') AS active_licences,"
            " (SELECT COUNT(*) FROM smr_outages WHERE module_id = ?"
            "   AND status IN ('planned','approved','in_progress'))"
            "   AS open_outages,"
            " (SELECT COUNT(*) FROM smr_safety_tests WHERE module_id = ?"
            "   AND status = 'scheduled' AND due_on < ?) AS overdue_tests,"
            " (SELECT COALESCE(SUM(generated_wh), 0)"
            "   FROM smr_generation_records WHERE module_id = ?"
            "   AND status IN ('confirmed','locked')) AS generated,"
            " (SELECT COUNT(*) FROM smr_generation_records"
            "   WHERE module_id = ? AND status IN ('confirmed','locked'))"
            "   AS generation_days",
            (*([row["id"]] * 6), today_iso(), row["id"], row["id"]),
        )
    )
    presented["efficiency_bp"] = ratio_bp(int(row["electric_power_w"]), int(row["thermal_power_w"]))
    presented["live_core_count"] = int(totals["live_cores"])
    presented["in_core_assemblies"] = int(totals["in_core"])
    presented["fresh_assemblies"] = int(totals["fresh"])
    presented["active_licence_count"] = int(totals["active_licences"])
    presented["open_outage_count"] = int(totals["open_outages"])
    presented["overdue_safety_tests"] = int(totals["overdue_tests"])
    presented["generated_wh"] = int(totals["generated"])
    presented["generation_days"] = int(totals["generation_days"])
    capacity_wh = int(row["electric_power_w"]) * 24 * int(totals["generation_days"])
    presented["capacity_factor_bp"] = ratio_bp(int(totals["generated"]), capacity_wh)
    return presented


get_module = entity.derived_presenter(module_row, present_module)
list_modules = entity.presenting_lister(
    "list_modules",
    _MODULE_SELECT,
    _MODULE_SPEC,
    "smr_modules.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "smr_modules.status", validate.choice_filter(MODULE_STATUSES, "status")),
        (
            "technology",
            "smr_modules.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
    get_module,
)


def add_module(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    technology: str,
    thermal_power_w: int,
    electric_power_w: int,
    design_life_years: int,
    refuel_interval_days: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    technology = validate.require_choice(technology, TECHNOLOGIES, "technology")
    require_positive(thermal_power_w, "thermal_power")
    require_positive(electric_power_w, "electric_power")
    if electric_power_w > thermal_power_w:
        raise errors.ValidationError(
            f"electric power {electric_power_w} W exceeds thermal power" f" {thermal_power_w} W",
            code="electric_exceeds_thermal",
        )
    if not 1 <= design_life_years <= 100:
        raise errors.ValidationError(
            "design_life_years must be between 1 and 100", code="design_life_out_of_range"
        )
    require_positive(refuel_interval_days, "refuel_interval")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="smr_modules",
            label="reactor module",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "technology": technology,
                "thermal_power_w": thermal_power_w,
                "electric_power_w": electric_power_w,
                "design_life_years": design_life_years,
                "refuel_interval_days": refuel_interval_days,
                "status": "planned",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="smrmodule.add",
            entity="smr_module",
            detail=f"{technology} module at {site_code}",
            present_row=lambda s, c: get_module(s, c),
        )
