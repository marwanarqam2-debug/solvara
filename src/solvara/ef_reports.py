"""Green ammonia and e-fuels reporting.

Reports read the same derived figures the registers present, so a
report can never disagree with ``show``. Bad news exits 1: an
active plant with no live safety case, no verified intensity
accounting, or a latest verified carbon intensity above its
limit; an offtake contract ending inside the horizon (or already
ended) with a take-or-pay shortfall; safety cases expired or
expiring and catalysts past replacement due; and verified
intensity records above the plant carbon limit or design energy.
"""

from __future__ import annotations

from solvara import (
    ef_catalysts,
    ef_intensity,
    ef_offtake,
    ef_plants,
    ef_safety,
    entity,
    sites,
)
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import half_up_div, ratio_bp
from solvara.validity import require_within_days


def plant_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Plant position: inventory, contracts, safety, carbon."""
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of").isoformat()
    rows: list[Payload] = []
    concern_plants: list[str] = []
    for plant in ef_plants.list_plants(store, site_code=site_code):
        carbon = ef_intensity.latest_verified_carbon(
            store, _plant_id(store, str(plant["code"])), day
        )
        above_limit = bool(
            carbon is not None and carbon > int(plant["carbon_limit_tenths_g_per_mj"])
        )
        concern = bool(
            plant["status"] == "active"
            and (int(plant["active_safety_cases"]) == 0 or carbon is None or above_limit)
        )
        if concern:
            concern_plants.append(str(plant["code"]))
        rows.append(
            {
                "plant": plant["code"],
                "site": plant["site"],
                "product": plant["product"],
                "status": plant["status"],
                "capacity_tonnes_per_day": plant["capacity_tonnes_per_day"],
                "inventory_tonnes": plant["inventory_tonnes"],
                "active_contracts": plant["active_contracts"],
                "open_shipments": plant["open_shipments"],
                "active_safety_cases": plant["active_safety_cases"],
                "verified_production_tonnes": plant["verified_production_tonnes"],
                "latest_carbon_tenths_g_per_mj": carbon,
                "carbon_limit_tenths_g_per_mj": plant["carbon_limit_tenths_g_per_mj"],
                "above_carbon_limit": above_limit,
                "concern": concern,
            }
        )
    return {
        "as_of": day,
        "site": site_code,
        "plant_count": len(rows),
        "active_plants": entity.count_where(rows, "status", "active"),
        "inventory_tonnes": entity.total_of(rows, "inventory_tonnes"),
        "open_shipments": entity.total_of(rows, "open_shipments"),
        "concern_plants": concern_plants,
        "has_plant_concern": bool(concern_plants),
        "plants": rows,
    }


def _plant_id(store: Store, code: str) -> int:
    return int(ef_plants.plant_row(store, code)["id"])


def contract_report(
    store: Store,
    *,
    plant_code: str | None = None,
    as_of: str | None = None,
    within_days: int = 90,
) -> Payload:
    """Offtake fulfilment and take-or-pay shortfall exposure."""
    require_within_days(within_days, 3650)
    day = date_or_today(as_of, "as_of")
    rows: list[Payload] = []
    shortfall_contracts: list[str] = []
    for contract in ef_offtake.list_contracts(store, plant_code=plant_code):
        days_to_end = (parse_day(str(contract["ends_on"]), "ends_on") - day).days
        shortfall = int(contract["take_or_pay_shortfall_tonnes"])
        concern = bool(
            shortfall > 0
            and (
                contract["status"] in ("expired", "terminated")
                or (contract["status"] == "active" and days_to_end <= within_days)
            )
        )
        if concern:
            shortfall_contracts.append(str(contract["code"]))
        rows.append(
            {
                "contract": contract["code"],
                "plant": contract["plant"],
                "buyer": contract["buyer"],
                "status": contract["status"],
                "ends_on": contract["ends_on"],
                "days_to_end": days_to_end,
                "total_tonnes": contract["total_tonnes"],
                "delivered_tonnes": contract["delivered_tonnes"],
                "remaining_tonnes": contract["remaining_tonnes"],
                "take_or_pay_shortfall_tonnes": shortfall,
                "delivered_value_cents": contract["delivered_value_cents"],
                "concern": concern,
            }
        )
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "contract_count": len(rows),
        "delivered_tonnes": entity.total_of(rows, "delivered_tonnes"),
        "remaining_tonnes": entity.total_of(rows, "remaining_tonnes"),
        "delivered_value_cents": entity.total_of(rows, "delivered_value_cents"),
        "shortfall_contracts": shortfall_contracts,
        "has_contract_concern": bool(shortfall_contracts),
        "contracts": rows,
    }


def safety_report(store: Store, *, as_of: str | None = None, within_days: int = 90) -> Payload:
    """Safety cases expired or expiring; catalysts past due."""
    require_within_days(within_days, 3650)
    day = date_or_today(as_of, "as_of")
    rows: list[Payload] = []
    expired: list[str] = []
    expiring: list[str] = []
    for case in ef_safety.list_safety(store):
        if case["status"] not in ("active", "suspended"):
            continue
        days = (parse_day(str(case["expires_on"]), "expires_on") - day).days
        if days < 0:
            expired.append(str(case["code"]))
        elif days <= within_days:
            expiring.append(str(case["code"]))
        rows.append(
            {
                "safety_case": case["code"],
                "plant": case["plant"],
                "kind": case["kind"],
                "status": case["status"],
                "expires_on": case["expires_on"],
                "days_to_expiry": days,
            }
        )
    due = [
        {
            "catalyst": catalyst["code"],
            "loop": catalyst["loop"],
            "plant": catalyst["plant"],
            "kind": catalyst["kind"],
            "status": catalyst["status"],
            "replacement_due_on": catalyst["replacement_due_on"],
            "remaining_life_days": catalyst["remaining_life_days"],
        }
        for catalyst in ef_catalysts.list_catalysts(store)
        if catalyst["replacement_due"]
    ]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "safety_case_count": len(rows),
        "expired": expired,
        "expiring": expiring,
        "catalysts_due": due,
        "has_safety_concern": bool(expired or expiring or due),
        "safety_cases": rows,
    }


def intensity_report(
    store: Store, *, plant_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Verified intensity position by plant and month."""
    day = date_or_today(as_of, "as_of").isoformat()
    rows: list[Payload] = []
    above_limit: list[str] = []
    above_design: list[str] = []
    records = [
        record
        for record in ef_intensity.list_intensity(store, plant_code=plant_code)
        if record["period"] <= day[:7]
    ]
    for record in records:
        if record["status"] == "verified" and record["above_carbon_limit"]:
            above_limit.append(str(record["code"]))
        if record["status"] == "verified" and record["above_design_energy"]:
            above_design.append(str(record["code"]))
        rows.append(
            {
                "record": record["code"],
                "plant": record["plant"],
                "period": record["period"],
                "status": record["status"],
                "production_tonnes": record["production_tonnes"],
                "specific_energy_kwh_per_tonne": record["specific_energy_kwh_per_tonne"],
                "renewable_share_bp": record["renewable_share_bp"],
                "carbon_tenths_g_per_mj": record["carbon_tenths_g_per_mj"],
                "above_carbon_limit": record["above_carbon_limit"],
                "above_design_energy": record["above_design_energy"],
            }
        )
    verified = [row for row in rows if row["status"] == "verified"]
    production = entity.total_of(verified, "production_tonnes")
    weighted_carbon = (
        half_up_div(
            sum(
                int(row["carbon_tenths_g_per_mj"]) * int(row["production_tonnes"])
                for row in verified
            ),
            production,
        )
        if production
        else None
    )
    by_plant = entity.grouped_rows(
        verified,
        "plant",
        lambda group: {
            "records": len(group),
            "production_tonnes": entity.total_of(group, "production_tonnes"),
            "above_limit_records": entity.count_flag(group, "above_carbon_limit"),
        },
    )
    return {
        "as_of": day,
        "record_count": len(rows),
        "verified_count": len(verified),
        "verified_production_tonnes": production,
        "weighted_carbon_tenths_g_per_mj": weighted_carbon,
        "renewable_share_bp": ratio_bp(
            sum(
                int(record["renewable_energy_mwh"])
                for record in records
                if record["status"] == "verified"
            ),
            sum(
                int(record["total_energy_mwh"])
                for record in records
                if record["status"] == "verified"
            ),
        ),
        "above_limit_records": above_limit,
        "above_design_records": above_design,
        "has_intensity_concern": bool(above_limit or above_design),
        "by_plant": by_plant,
        "records": rows,
    }
