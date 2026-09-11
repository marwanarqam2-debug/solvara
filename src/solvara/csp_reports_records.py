"""CSP output, storage, mirror and dispatch reporting.

Split from ``csp_reports`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``csp_reports``, which
import surface.
"""

from __future__ import annotations

from solvara import csp, sites
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_window
from solvara.units import format_cents, format_kwh, mean_int, ratio_bp, require_bp

DEFAULT_RESERVE_BP = 2000


def _plants(store: Store, site_code: str | None, plant_code: str | None) -> list[Row]:
    sites.check_site_filter(store, site_code)
    if plant_code is not None:
        return [csp.plant_row(store, plant_code)]
    return store.fetch_all(
        "SELECT csp_plants.*, sites.code AS site_code FROM csp_plants"
        " JOIN sites ON sites.id = csp_plants.site_id"
        " WHERE (? IS NULL OR sites.code = ?) ORDER BY csp_plants.code",
        (site_code, site_code),
    )


def output_report(
    store: Store,
    *,
    site_code: str | None = None,
    plant_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Confirmed/locked CSP output by plant with derived efficiency."""
    start, end = day_window(from_on, to_on)
    plants = _plants(store, site_code, plant_code)
    by_plant: list[Payload] = []
    records: list[Payload] = []
    for plant in plants:
        rows = store.fetch_all(
            "SELECT * FROM csp_output_records WHERE plant_id = ?"
            " AND status IN ('confirmed','locked')"
            " AND (? IS NULL OR period_on >= ?)"
            " AND (? IS NULL OR period_on <= ?)"
            " ORDER BY period_on, code",
            (plant["id"], start, start, end, end),
        )
        thermal = sum(int(r["solar_thermal_wh"]) for r in rows)
        electric = sum(int(r["electric_wh"]) for r in rows)
        auxiliary = sum(int(r["auxiliary_wh"]) for r in rows)
        minutes = sum(int(r["operating_minutes"]) for r in rows)
        by_plant.append(
            {
                "plant": plant["code"],
                "site": plant["site_code"],
                "technology": plant["technology"],
                "records": len(rows),
                "solar_thermal_wh": thermal,
                "solar_thermal_kwh": format_kwh(thermal),
                "electric_wh": electric,
                "electric_kwh": format_kwh(electric),
                "auxiliary_wh": auxiliary,
                "net_electric_wh": electric - auxiliary,
                "net_electric_kwh": format_kwh(electric - auxiliary),
                "operating_minutes": minutes,
                "conversion_bp": ratio_bp(electric, thermal),
                "capacity_factor_bp": ratio_bp(
                    electric, int(plant["rated_power_w"]) * 24 * len(rows)
                ),
                "auxiliary_share_bp": ratio_bp(auxiliary, electric),
            }
        )
        for r in rows:
            records.append(
                {
                    "record": r["code"],
                    "plant": plant["code"],
                    "period_on": r["period_on"],
                    "solar_thermal_wh": int(r["solar_thermal_wh"]),
                    "electric_wh": int(r["electric_wh"]),
                    "auxiliary_wh": int(r["auxiliary_wh"]),
                    "operating_minutes": int(r["operating_minutes"]),
                    "conversion_bp": ratio_bp(int(r["electric_wh"]), int(r["solar_thermal_wh"])),
                    "status": r["status"],
                }
            )
    thermal_total = sum(int(p["solar_thermal_wh"]) for p in by_plant)
    electric_total = sum(int(p["electric_wh"]) for p in by_plant)
    auxiliary_total = sum(int(p["auxiliary_wh"]) for p in by_plant)
    return {
        "from": start,
        "to": end,
        "plant_count": len(plants),
        "record_count": len(records),
        "solar_thermal_wh": thermal_total,
        "solar_thermal_kwh": format_kwh(thermal_total),
        "electric_wh": electric_total,
        "electric_kwh": format_kwh(electric_total),
        "auxiliary_wh": auxiliary_total,
        "net_electric_wh": electric_total - auxiliary_total,
        "net_electric_kwh": format_kwh(electric_total - auxiliary_total),
        "conversion_bp": ratio_bp(electric_total, thermal_total),
        "mean_daily_electric_wh": mean_int([int(r["electric_wh"]) for r in records]),
        "by_plant": by_plant,
        "records": records,
    }


def storage_report(
    store: Store,
    *,
    site_code: str | None = None,
    plant_code: str | None = None,
    reserve_bp: int = DEFAULT_RESERVE_BP,
) -> Payload:
    """Live storage fill against reserve, plus low fluid stocks."""
    require_bp(reserve_bp, "reserve")
    plants = _plants(store, site_code, plant_code)
    units: list[Payload] = []
    fluids: list[Payload] = []
    for plant in plants:
        for row in store.fetch_all(
            "SELECT * FROM thermal_storage_units WHERE plant_id = ?"
            " AND status != 'retired' ORDER BY code",
            (plant["id"],),
        ):
            fill = ratio_bp(int(row["stored_thermal_wh"]), int(row["capacity_thermal_wh"]))
            units.append(
                {
                    "storage": row["code"],
                    "plant": plant["code"],
                    "site": plant["site_code"],
                    "medium": row["medium"],
                    "status": row["status"],
                    "capacity_thermal_wh": int(row["capacity_thermal_wh"]),
                    "stored_thermal_wh": int(row["stored_thermal_wh"]),
                    "stored_thermal_kwh": format_kwh(int(row["stored_thermal_wh"])),
                    "fill_bp": fill,
                    "below_reserve": bool(
                        row["status"] == "active" and fill is not None and fill < reserve_bp
                    ),
                    "hours_at_discharge_rate": int(row["stored_thermal_wh"])
                    // int(row["discharge_rate_w"]),
                }
            )
        for row in store.fetch_all(
            "SELECT * FROM csp_fluid_stocks WHERE plant_id = ?"
            " AND status != 'retired' ORDER BY code",
            (plant["id"],),
        ):
            value = int(row["inventory_kg"]) * int(row["unit_cost_cents_per_kg"])
            fluids.append(
                {
                    "stock": row["code"],
                    "plant": plant["code"],
                    "site": plant["site_code"],
                    "fluid_kind": row["fluid_kind"],
                    "status": row["status"],
                    "inventory_kg": int(row["inventory_kg"]),
                    "capacity_kg": int(row["capacity_kg"]),
                    "min_level_kg": int(row["min_level_kg"]),
                    "fill_bp": ratio_bp(int(row["inventory_kg"]), int(row["capacity_kg"])),
                    "below_min_level": int(row["inventory_kg"]) < int(row["min_level_kg"]),
                    "inventory_value_cents": value,
                    "inventory_value_usd": format_cents(value),
                }
            )
    below_reserve = sum(1 for u in units if u["below_reserve"])
    below_min = sum(1 for f in fluids if f["below_min_level"])
    capacity = sum(int(u["capacity_thermal_wh"]) for u in units)
    stored = sum(int(u["stored_thermal_wh"]) for u in units)
    return {
        "reserve_bp": reserve_bp,
        "plant_count": len(plants),
        "storage_count": len(units),
        "capacity_thermal_wh": capacity,
        "stored_thermal_wh": stored,
        "stored_thermal_kwh": format_kwh(stored),
        "fill_bp": ratio_bp(stored, capacity),
        "below_reserve_count": below_reserve,
        "fluid_stock_count": len(fluids),
        "below_min_level_count": below_min,
        "fluid_value_cents": sum(int(f["inventory_value_cents"]) for f in fluids),
        "has_concern": below_reserve > 0 or below_min > 0,
        "storage_units": units,
        "fluid_stocks": fluids,
    }
