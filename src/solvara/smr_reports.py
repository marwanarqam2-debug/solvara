"""SMR reporting: fleet generation, safety position, fuel and waste.

Each report derives from the same presenters ``show`` uses, so a
report row and a shown entity can never disagree, and carries the
negative flag the CLI exits 1 on.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara import smr_fuel as fuel
from solvara import smr_modules as modules
from solvara import smr_safety as safety
from solvara import smr_waste as waste
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp


def fleet_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Generation and capacity factor by module; concern is an
    operating module with no active operating licence, overdue
    safety tests, or no confirmed generation yet."""
    day = day_or_today(as_of, "as_of")
    sites.require_site_filter(store, site_code)
    rows: list[Payload] = []
    for m in modules.list_modules(store, site_code=site_code):
        licences = modules.list_licences(store, module_code=str(m["code"]), status="active")
        operating_licence = any(
            lic["kind"] == "operating" and str(lic["expires_on"]) >= day for lic in licences
        )
        rows.append(
            {
                "module": m["code"],
                "site": m["site"],
                "technology": m["technology"],
                "status": m["status"],
                "electric_power_w": m["electric_power_w"],
                "electric_power_kw": m["electric_power_kw"],
                "generated_wh": m["generated_wh"],
                "generation_days": m["generation_days"],
                "capacity_factor_bp": m["capacity_factor_bp"],
                "in_core_assemblies": m["in_core_assemblies"],
                "open_outage_count": m["open_outage_count"],
                "overdue_safety_tests": m["overdue_safety_tests"],
                "operating_licence": operating_licence,
            }
        )
    concern = any(
        (
            r["status"] == "operating"
            and (not r["operating_licence"] or int(r["generation_days"]) == 0)
        )
        or int(r["overdue_safety_tests"]) > 0
        for r in rows
    )
    capacity_wh = sum(int(r["generation_days"]) * 24 * int(r["electric_power_w"]) for r in rows)
    return {
        "as_of": day,
        "module_count": len(rows),
        "operating_count": entity.count_where(rows, "status", "operating"),
        "generated_wh": entity.total_of(rows, "generated_wh"),
        "capacity_factor_bp": ratio_bp(entity.total_of(rows, "generated_wh"), capacity_wh),
        "open_outage_count": entity.total_of(rows, "open_outage_count"),
        "overdue_safety_tests": entity.total_of(rows, "overdue_safety_tests"),
        "has_fleet_concern": concern,
        "modules": rows,
    }


def safety_report(store: Store, *, as_of: str | None = None) -> Payload:
    """Overdue/failed safety tests, radiation exceedances and
    licences expiring within ninety days or already lapsed."""
    day = day_or_today(as_of, "as_of")
    tests = safety.list_tests(store)
    monitors = safety.list_monitors(store)
    licences = modules.list_licences(store, status="active")
    horizon = parse_day(day).toordinal() + 90
    licence_rows: list[Payload] = [
        {
            "licence": lic["code"],
            "module": lic["module"],
            "kind": lic["kind"],
            "expires_on": lic["expires_on"],
            "days_to_expiry": parse_day(str(lic["expires_on"])).toordinal()
            - parse_day(day).toordinal(),
            "lapsed": str(lic["expires_on"]) < day,
        }
        for lic in licences
        if parse_day(str(lic["expires_on"])).toordinal() <= horizon
    ]
    test_rows: list[Payload] = [
        {
            "test": t["code"],
            "module": t["module"],
            "system": t["system"],
            "due_on": t["due_on"],
            "status": t["status"],
            "overdue": t["overdue"],
            "days_overdue": t["days_overdue"],
        }
        for t in tests
        if t["overdue"] or t["status"] == "failed"
    ]
    monitor_rows: list[Payload] = [
        {
            "monitor": m["code"],
            "module": m["module"],
            "kind": m["kind"],
            "status": m["status"],
            "exceedance_count": m["exceedance_count"],
            "overdue": m["overdue"],
            "last_reading_on": m["last_reading_on"],
        }
        for m in monitors
        if int(m["exceedance_count"]) > 0 or m["overdue"]
    ]
    return {
        "as_of": day,
        "test_count": len(tests),
        "overdue_test_count": entity.count_flag(tests, "overdue"),
        "failed_test_count": entity.count_where(tests, "status", "failed"),
        "monitor_count": len(monitors),
        "exceedance_count": entity.total_of(monitors, "exceedance_count"),
        "licence_count": len(licences),
        "expiring_licence_count": len(licence_rows),
        "has_safety_concern": bool(test_rows or monitor_rows)
        or any(bool(r["lapsed"]) for r in licence_rows),
        "tests": test_rows,
        "monitors": monitor_rows,
        "licences": licence_rows,
    }


def fuel_report(store: Store, *, as_of: str | None = None) -> Payload:
    """Assemblies by state, live cores and cask fill; concern is a
    cask at capacity or heat limit, or spent fuel with no cask."""
    day = day_or_today(as_of, "as_of")
    assemblies = fuel.list_assemblies(store)
    cores = fuel.list_cores(store)
    casks = waste.list_casks(store)
    by_status = entity.grouped_rows(
        assemblies,
        "status",
        lambda rows: {
            "count": len(rows),
            "heavy_metal_grams": entity.total_of(rows, "heavy_metal_grams"),
        },
    )
    cask_rows: list[Payload] = [
        {
            "cask": c["code"],
            "module": c["module"],
            "kind": c["kind"],
            "status": c["status"],
            "loaded_assemblies": c["loaded_assemblies"],
            "capacity_assemblies": c["capacity_assemblies"],
            "fill_bp": c["fill_bp"],
            "heat_bp": c["heat_bp"],
        }
        for c in casks
    ]
    spent = entity.count_where(assemblies, "status", "spent")
    loading = entity.count_where(casks, "status", "loading")
    return {
        "as_of": day,
        "assembly_count": len(assemblies),
        "fresh_count": entity.count_where(assemblies, "status", "fresh"),
        "in_core_count": entity.count_where(assemblies, "status", "in_core"),
        "spent_count": spent,
        "in_cask_count": entity.count_where(assemblies, "status", "in_cask"),
        "live_core_count": sum(1 for c in cores if c["status"] in ("loaded", "operating")),
        "cask_count": len(casks),
        "has_fuel_concern": any(
            int(r["fill_bp"] or 0) >= 10000 or int(r["heat_bp"] or 0) >= 10000
            for r in cask_rows
            if r["status"] == "loading"
        )
        or (spent > 0 and loading == 0),
        "assemblies_by_status": by_status,
        "casks": cask_rows,
    }
