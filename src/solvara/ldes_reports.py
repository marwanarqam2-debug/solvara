"""LDES reporting: fleet, efficiency, dispatch and contract cover.

Every figure is derived from the registers at report time — stored
energy, completed cycles, dispatch outcomes, active contracts — so
a report can never disagree with the plant it summarises. Reports
that need attention say so in a boolean the CLI turns into exit 1:
a heavily degraded or near-empty operating unit, round-trip
efficiency far below the fleet's own nameplate, failed or
under-delivered dispatches, contracts expiring inside the window.
"""

from __future__ import annotations

from solvara import entity, sites, validate
from solvara.errors import ValidationError
from solvara.ldes import degraded_bp, list_units, round_trip_bp, unit_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_window, parse_day
from solvara.units import format_cents, format_kwh, half_up_div, ratio_bp

# An operating unit degraded past this share of nameplate, or within
# this margin of its minimum SoC, needs attention.
DEGRADED_ATTENTION_BP = 2_000
LOW_SOC_MARGIN_BP = 500
# Realised round-trip efficiency below this is a plant problem, not
# weather: even thermal storage should clear it.
RTE_ATTENTION_BP = 4_000
FULFILMENT_ATTENTION_BP = 9_000


def fleet_report(
    store: Store,
    *,
    site_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> Payload:
    """Fleet inventory, degradation and augmentation pipeline."""
    sites.check_site_filter(store, site_code)
    units = list_units(store, site_code=site_code, status=status, kind=kind)
    capacity = sum(int(u["current_capacity_wh"]) for u in units)
    nameplate = sum(int(u["nameplate_capacity_wh"]) for u in units)
    stored = sum(int(u["stored_wh"]) for u in units)
    operating = [u for u in units if u["status"] == "operating"]
    attention_units = [
        str(u["code"])
        for u in operating
        if int(u["degraded_bp"]) >= DEGRADED_ATTENTION_BP
        or int(u["soc_bp"]) <= int(u["min_soc_bp"]) + LOW_SOC_MARGIN_BP
    ]
    pipeline = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS open_works,"
            " COALESCE(SUM(cost_cents), 0) AS open_cost_cents"
            " FROM ldes_augmentations"
            " WHERE status IN ('planned','approved','in_progress')"
        )
    )

    def totals(rows: list[Payload]) -> dict[str, object]:
        cap = sum(int(r["current_capacity_wh"]) for r in rows)
        sto = sum(int(r["stored_wh"]) for r in rows)
        return {
            "unit_count": len(rows),
            "current_capacity_wh": cap,
            "stored_wh": sto,
            "soc_bp": ratio_bp(sto, cap),
            "discharge_power_w": sum(int(r["discharge_power_w"]) for r in rows),
        }

    return {
        "unit_count": len(units),
        "operating_count": len(operating),
        "nameplate_capacity_wh": nameplate,
        "current_capacity_wh": capacity,
        "current_capacity_kwh": format_kwh(capacity),
        "stored_wh": stored,
        "stored_kwh": format_kwh(stored),
        "soc_bp": ratio_bp(stored, capacity),
        "fleet_degraded_bp": ratio_bp(nameplate - capacity, nameplate),
        "charge_power_w": sum(int(u["charge_power_w"]) for u in units),
        "discharge_power_w": sum(int(u["discharge_power_w"]) for u in units),
        "contracted_power_w": sum(int(u["contracted_power_w"]) for u in units),
        "live_cycles": sum(int(u["live_cycles"]) for u in units),
        "open_augmentations": int(pipeline["open_works"]),
        "open_augmentation_cost_cents": int(pipeline["open_cost_cents"]),
        "by_kind": entity.grouped_rows(units, "kind", totals),
        "by_status": entity.grouped_rows(units, "status", totals),
        "units": units,
        "attention_units": attention_units,
        "attention": bool(attention_units),
    }


def efficiency_report(
    store: Store,
    *,
    unit_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Realised round-trip efficiency from completed cycles.

    Round-trip efficiency is grid energy discharged over grid energy
    charged across completed cycles; losses are the difference.
    Equivalent full cycles discharge the current capacity once.
    """
    start, end = day_window(from_on, to_on)
    unit_filter = validate.optional_code(unit_code, "unit")
    rows = store.fetch_all(
        "SELECT ldes_cycles.*, ldes_units.code AS unit_code,"
        " ldes_units.current_capacity_wh, ldes_units.charge_efficiency_bp,"
        " ldes_units.discharge_efficiency_bp FROM ldes_cycles"
        " JOIN ldes_units ON ldes_units.id = ldes_cycles.unit_id"
        " WHERE ldes_cycles.status = 'completed'"
        " AND (? IS NULL OR ldes_units.code = ?)"
        " AND (? IS NULL OR substr(ldes_cycles.starts_at, 1, 10) >= ?)"
        " AND (? IS NULL OR substr(ldes_cycles.starts_at, 1, 10) <= ?)"
        " ORDER BY ldes_units.code, ldes_cycles.starts_at",
        (unit_filter, unit_filter, start, start, end, end),
    )
    if unit_filter is not None:
        # An unknown unit must refuse, not report an empty fleet.
        unit_row(store, unit_filter)

    def summarise(cycles: list[dict[str, object]]) -> dict[str, object]:
        charged = sum(int(c["realised_energy_wh"]) for c in cycles if c["direction"] == "charge")
        discharged = sum(
            int(c["realised_energy_wh"]) for c in cycles if c["direction"] == "discharge"
        )
        planned = sum(int(c["planned_energy_wh"]) for c in cycles)
        realised = charged + discharged
        return {
            "completed_cycles": len(cycles),
            "charged_wh": charged,
            "discharged_wh": discharged,
            "loss_wh": charged - discharged,
            "round_trip_bp": ratio_bp(discharged, charged),
            "planned_wh": planned,
            "realised_wh": realised,
            "variance_bp": ratio_bp(realised - planned, planned),
        }

    by_unit: list[Payload] = []
    for code in sorted({str(r["unit_code"]) for r in rows}):
        cycles = [r for r in rows if r["unit_code"] == code]
        first = cycles[0]
        discharged = sum(
            int(c["realised_energy_wh"]) for c in cycles if c["direction"] == "discharge"
        )
        by_unit.append(
            {
                "unit": code,
                **summarise(cycles),  # type: ignore[arg-type]
                "nameplate_round_trip_bp": round_trip_bp(first),
                "equivalent_cycles_bp": half_up_div(
                    discharged * 10_000, int(first["current_capacity_wh"])
                ),
            }
        )
    total = summarise(rows)  # type: ignore[arg-type]
    rte = total["round_trip_bp"]
    return {
        **total,
        "by_unit": by_unit,
        "attention": rte is not None and int(rte) < RTE_ATTENTION_BP,  # type: ignore[arg-type]
    }


def dispatch_report(
    store: Store,
    *,
    unit_code: str | None = None,
    site_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Scheduled versus realised dispatch, fulfilment and settlement."""
    sites.check_site_filter(store, site_code)
    start, end = day_window(from_on, to_on)
    unit_filter = validate.optional_code(unit_code, "unit")
    site_filter = validate.optional_code(site_code, "site")
    rows = store.fetch_all(
        "SELECT ldes_dispatches.*, ldes_units.code AS unit_code"
        " FROM ldes_dispatches"
        " JOIN ldes_units ON ldes_units.id = ldes_dispatches.unit_id"
        " JOIN sites ON sites.id = ldes_units.site_id"
        " WHERE (? IS NULL OR ldes_units.code = ?)"
        " AND (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR substr(ldes_dispatches.starts_at, 1, 10) >= ?)"
        " AND (? IS NULL OR substr(ldes_dispatches.starts_at, 1, 10) <= ?)"
        " ORDER BY ldes_dispatches.starts_at, ldes_dispatches.code",
        (unit_filter, unit_filter, site_filter, site_filter, start, start, end, end),
    )
    completed = [r for r in rows if r["status"] == "completed"]
    scheduled = sum(int(r["scheduled_energy_wh"]) for r in completed)
    realised = sum(int(r["realised_energy_wh"] or 0) for r in completed)
    settled = sum(int(r["settled_milli_cents"] or 0) for r in completed)
    failed = sum(1 for r in rows if r["status"] == "failed")
    fulfilment = ratio_bp(realised, scheduled)
    return {
        "dispatch_count": len(rows),
        "completed_count": len(completed),
        "failed_count": failed,
        "live_count": sum(1 for r in rows if r["status"] in ("scheduled", "dispatched")),
        "scheduled_wh": scheduled,
        "realised_wh": realised,
        "fulfilment_bp": fulfilment,
        "variance_bp": ratio_bp(realised - scheduled, scheduled),
        "settled_milli_cents": settled,
        "settled_usd": format_cents(half_up_div(settled, 1_000)),
        "deviation_count": sum(1 for r in completed if r["deviation_note"]),
        "by_direction": entity.grouped_rows(
            [
                {
                    "direction": r["direction"],
                    "scheduled_energy_wh": int(r["scheduled_energy_wh"]),
                    "realised_energy_wh": int(r["realised_energy_wh"] or 0),
                }
                for r in completed
            ],
            "direction",
            lambda rs: {
                "dispatches": len(rs),
                "scheduled_wh": sum(int(r["scheduled_energy_wh"]) for r in rs),
                "realised_wh": sum(int(r["realised_energy_wh"]) for r in rs),
            },
        ),
        "attention": failed > 0
        or (fulfilment is not None and fulfilment < FULFILMENT_ATTENTION_BP),
    }


def contract_report(
    store: Store, *, as_of: str, within_days: int = 90, site_code: str | None = None
) -> Payload:
    """Active contract cover against plant, and near-term expiries."""
    sites.check_site_filter(store, site_code)
    day = parse_day(as_of, "as_of")
    if within_days < 0:
        raise ValidationError("within_days must not be negative", code="negative_value")
    site_filter = validate.optional_code(site_code, "site")
    units = store.fetch_all(
        "SELECT ldes_units.*, sites.code AS site_code FROM ldes_units"
        " JOIN sites ON sites.id = ldes_units.site_id"
        " WHERE ldes_units.status != 'retired'"
        " AND (? IS NULL OR sites.code = ?) ORDER BY ldes_units.code",
        (site_filter, site_filter),
    )
    cover: list[Payload] = []
    expiring: list[Payload] = []
    monthly_fee = 0
    for unit in units:
        contracts = store.fetch_all(
            "SELECT * FROM ldes_contracts WHERE unit_id = ? AND status = 'active'"
            " ORDER BY ends_on, code",
            (unit["id"],),
        )
        power = sum(int(c["contracted_power_w"]) for c in contracts)
        capacity = sum(int(c["contracted_capacity_wh"]) for c in contracts)
        monthly_fee += sum(int(c["monthly_fee_cents"]) for c in contracts)
        cover.append(
            {
                "unit": unit["code"],
                "site": unit["site_code"],
                "status": unit["status"],
                "active_contracts": len(contracts),
                "contracted_power_w": power,
                "discharge_power_w": int(unit["discharge_power_w"]),
                "power_cover_bp": ratio_bp(power, int(unit["discharge_power_w"])),
                "contracted_capacity_wh": capacity,
                "current_capacity_wh": int(unit["current_capacity_wh"]),
                "capacity_cover_bp": ratio_bp(capacity, int(unit["current_capacity_wh"])),
                "degraded_bp": degraded_bp(unit),
                "overcommitted": power > int(unit["discharge_power_w"])
                or capacity > int(unit["current_capacity_wh"]),
            }
        )
        for contract in contracts:
            days_left = (parse_day(str(contract["ends_on"])) - day).days
            if days_left <= within_days:
                expiring.append(
                    {
                        "contract": contract["code"],
                        "unit": unit["code"],
                        "counterparty": contract["counterparty"],
                        "ends_on": contract["ends_on"],
                        "days_left": days_left,
                        "monthly_fee_cents": int(contract["monthly_fee_cents"]),
                    }
                )
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "unit_count": len(cover),
        "active_contracts": sum(int(c["active_contracts"]) for c in cover),
        "monthly_fee_cents": monthly_fee,
        "monthly_fee": format_cents(monthly_fee),
        "annual_fee_cents": monthly_fee * 12,
        "cover": cover,
        "expiring": expiring,
        "expiring_count": len(expiring),
        "attention": bool(expiring) or any(bool(c["overcommitted"]) for c in cover),
    }
