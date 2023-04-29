"""Hydrogen reports: summary, fulfilment, inventory, outliers, ledger.

Summary aggregates confirmed/locked production (drafts are counted
separately, never in totals) with a monthly specific-consumption
trend and inventory by site. Fulfilment prices one contract month
against its take-or-pay floor. Inventory reports headroom, fill and
how long stock has sat since the last inbound movement. Outliers
lists production whose specific consumption deviates from the
nameplate expectation beyond a threshold. The delivery ledger is
the chronological export of offtake deliveries with totals.
"""

from __future__ import annotations

from solvara import hydrogen, hydrogen_storage, offtake
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import add_months, parse_day, parse_month
from solvara.units import format_cents, format_milliunits, ratio_bp, require_threshold_bp

COUNTED_STATUSES = ("confirmed", "locked")


def _counted_production(
    store: Store, site_code: str | None, electrolyser_code: str | None
) -> list[Payload]:
    rows = hydrogen.list_production(store, site_code=site_code, electrolyser_code=electrolyser_code)
    return [row for row in rows if row["status"] in COUNTED_STATUSES]


def _production_totals(rows: list[Payload]) -> dict[str, int | None]:
    kg = sum(int(row["hydrogen_kg_milli"]) for row in rows)
    kwh = sum(int(row["electricity_kwh"]) for row in rows)
    return {
        "records": len(rows),
        "hydrogen_kg_milli": kg,
        "electricity_kwh": kwh,
        "water_litres": sum(int(row["water_litres"]) for row in rows),
        "specific_milli_kwh_per_kg": hydrogen.specific_milli(kwh, kg) if kg else None,
    }


def hydrogen_summary(
    store: Store, *, site_code: str | None = None, electrolyser_code: str | None = None
) -> Payload:
    """Production totals, monthly trend and inventory by site."""
    if site_code is not None:
        get_site_row(store, site_code)
    if electrolyser_code is not None:
        hydrogen.electrolyser_row(store, electrolyser_code)
    counted = _counted_production(store, site_code, electrolyser_code)
    drafts = [
        row
        for row in hydrogen.list_production(
            store, site_code=site_code, electrolyser_code=electrolyser_code, status="draft"
        )
    ]
    months: dict[str, list[Payload]] = {}
    units: dict[str, list[Payload]] = {}
    for row in counted:
        months.setdefault(str(row["period_on"])[:7], []).append(row)
        units.setdefault(str(row["electrolyser"]), []).append(row)
    trend: list[Payload] = []
    for period in sorted(months):
        totals = _production_totals(months[period])
        trend.append({"period": period, **totals})
    unit_rows: list[Payload] = []
    for code in sorted(units):
        unit = hydrogen.get_electrolyser(store, code)
        totals = _production_totals(units[code])
        unit_rows.append(
            {
                "electrolyser": code,
                "site": unit["site"],
                "technology": unit["technology"],
                "status": unit["status"],
                "expected_specific_milli_kwh_per_kg": unit["expected_specific_milli_kwh_per_kg"],
                **totals,
            }
        )
    vessels = hydrogen_storage.list_storage(store, site_code=site_code)
    sites: dict[str, list[Payload]] = {}
    for vessel in vessels:
        sites.setdefault(str(vessel["site"]), []).append(vessel)
    site_rows: list[Payload] = []
    for code in sorted(sites):
        capacity = sum(int(v["capacity_kg_milli"]) for v in sites[code])
        inventory = sum(int(v["inventory_kg_milli"]) for v in sites[code])
        site_rows.append(
            {
                "site": code,
                "storage_count": len(sites[code]),
                "capacity_kg_milli": capacity,
                "inventory_kg_milli": inventory,
                "inventory_kg": format_milliunits(inventory),
                "headroom_kg_milli": capacity - inventory,
                "fill_bp": ratio_bp(inventory, capacity),
            }
        )
    overall = _production_totals(counted)
    return {
        "site": site_code,
        "electrolyser": electrolyser_code,
        **overall,
        "hydrogen_kg": format_milliunits(int(overall["hydrogen_kg_milli"] or 0)),
        "draft_records": len(drafts),
        "draft_hydrogen_kg_milli": sum(int(row["hydrogen_kg_milli"]) for row in drafts),
        "inventory_kg_milli": sum(int(row["inventory_kg_milli"]) for row in site_rows),
        "capacity_kg_milli": sum(int(row["capacity_kg_milli"]) for row in site_rows),
        "trend": trend,
        "electrolysers": unit_rows,
        "sites": site_rows,
    }


def fulfilment_report(store: Store, *, contract_code: str, period: str) -> Payload:
    """One contract month against its take-or-pay floor."""
    parse_month(period, "period")
    period = period.strip()
    contract = offtake.contract_row(store, contract_code)
    figures = offtake.period_fulfilment(store, contract, period)
    deliveries = [
        row
        for row in offtake.list_deliveries(store, contract_code=contract_code)
        if str(row["delivery_on"])[:7] == period
    ]
    liability = int(figures["shortfall_liability_cents"] or 0)
    return {
        "contract": contract_code,
        "counterparty": contract["counterparty"],
        "site": contract["site_code"],
        "contract_status": contract["status"],
        "period": period,
        **figures,
        "contracted_kg": format_milliunits(int(figures["contracted_kg_milli"] or 0)),
        "delivered_kg": format_milliunits(int(figures["delivered_kg_milli"] or 0)),
        "shortfall_kg": format_milliunits(int(figures["shortfall_kg_milli"] or 0)),
        "shortfall_liability_usd": format_cents(liability),
        "take_or_pay_bp": int(contract["take_or_pay_bp"]),
        "delivery_count": len(deliveries),
        "scheduled_kg_milli": sum(
            int(row["quantity_kg_milli"]) for row in deliveries if row["status"] == "scheduled"
        ),
        "shortfall": int(figures["shortfall_kg_milli"] or 0) > 0,
    }


def inventory_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    stale_days: int = 90,
) -> Payload:
    """Headroom, fill and stock age per vessel; exit 1 on stale/full."""
    day = parse_day(as_of, "as_of")
    if stale_days < 0:
        raise ValidationError("stale_days must not be negative", code="negative_value")
    if site_code is not None:
        get_site_row(store, site_code)
    rows: list[Payload] = []
    for vessel in hydrogen_storage.list_storage(store, site_code=site_code):
        last_in = vessel["last_in_on"]
        age_days = (
            (day - parse_day(str(last_in), "last_in_on")).days
            if last_in and int(vessel["inventory_kg_milli"]) > 0
            else None
        )
        rows.append(
            {
                "storage": vessel["code"],
                "site": vessel["site"],
                "storage_type": vessel["storage_type"],
                "status": vessel["status"],
                "capacity_kg_milli": vessel["capacity_kg_milli"],
                "inventory_kg_milli": vessel["inventory_kg_milli"],
                "inventory_kg": vessel["inventory_kg"],
                "headroom_kg_milli": vessel["headroom_kg_milli"],
                "fill_bp": vessel["fill_bp"],
                "last_in_on": last_in,
                "last_movement_on": vessel["last_movement_on"],
                "stock_age_days": age_days,
                "stale": age_days is not None and age_days > stale_days,
                "nearly_full": int(vessel["fill_bp"] or 0) >= 9_500,
            }
        )
    rows.sort(key=lambda row: (-int(row["fill_bp"] or 0), str(row["storage"])))
    capacity = sum(int(row["capacity_kg_milli"]) for row in rows)
    inventory = sum(int(row["inventory_kg_milli"]) for row in rows)
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "stale_days": stale_days,
        "storage_count": len(rows),
        "capacity_kg_milli": capacity,
        "inventory_kg_milli": inventory,
        "inventory_kg": format_milliunits(inventory),
        "headroom_kg_milli": capacity - inventory,
        "fill_bp": ratio_bp(inventory, capacity),
        "stale_count": sum(1 for row in rows if row["stale"]),
        "nearly_full_count": sum(1 for row in rows if row["nearly_full"]),
        "attention": any(row["stale"] or row["nearly_full"] for row in rows),
        "vessels": rows,
    }


def outlier_report(
    store: Store,
    *,
    threshold_bp: int = 1_000,
    site_code: str | None = None,
    electrolyser_code: str | None = None,
) -> Payload:
    """Production deviating from nameplate expectation beyond threshold."""
    require_threshold_bp(threshold_bp, "threshold")
    if site_code is not None:
        get_site_row(store, site_code)
    if electrolyser_code is not None:
        hydrogen.electrolyser_row(store, electrolyser_code)
    rows: list[Payload] = []
    examined = hydrogen.list_production(
        store, site_code=site_code, electrolyser_code=electrolyser_code
    )
    for row in examined:
        deviation = int(row["deviation_bp"])
        if abs(deviation) <= threshold_bp:
            continue
        rows.append(
            {
                "production": row["code"],
                "electrolyser": row["electrolyser"],
                "site": row["site"],
                "period_on": row["period_on"],
                "status": row["status"],
                "hydrogen_kg_milli": row["hydrogen_kg_milli"],
                "specific_milli_kwh_per_kg": row["specific_milli_kwh_per_kg"],
                "expected_specific_milli_kwh_per_kg": row["expected_specific_milli_kwh_per_kg"],
                "deviation_bp": deviation,
                "direction": "above" if deviation > 0 else "below",
            }
        )
    rows.sort(key=lambda row: (-abs(int(row["deviation_bp"])), str(row["production"])))
    return {
        "site": site_code,
        "electrolyser": electrolyser_code,
        "threshold_bp": threshold_bp,
        "examined": len(examined),
        "outlier_count": len(rows),
        "above_count": sum(1 for row in rows if row["direction"] == "above"),
        "below_count": sum(1 for row in rows if row["direction"] == "below"),
        "outliers_found": bool(rows),
        "outliers": rows,
    }


def delivery_ledger(
    store: Store,
    *,
    contract_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Chronological delivery ledger export with quantity/money totals."""
    if contract_code is not None:
        offtake.contract_row(store, contract_code)
    start = parse_day(from_on, "from").isoformat() if from_on else None
    end = parse_day(to_on, "to").isoformat() if to_on else None
    if start and end and end < start:
        raise ValidationError("to must not precede from", code="bad_period")
    entries: list[Payload] = []
    for delivery in offtake.list_deliveries(store, contract_code=contract_code):
        if start and str(delivery["delivery_on"]) < start:
            continue
        if end and str(delivery["delivery_on"]) > end:
            continue
        entries.append(
            {
                "date": delivery["delivery_on"],
                "code": delivery["code"],
                "contract": delivery["contract"],
                "counterparty": delivery["counterparty"],
                "storage": delivery["storage"],
                "site": delivery["site"],
                "quantity_kg_milli": delivery["quantity_kg_milli"],
                "quantity_kg": delivery["quantity_kg"],
                "amount_cents": delivery["amount_cents"],
                "invoiced_cents": delivery["invoiced_cents"],
                "status": delivery["status"],
            }
        )
    entries.sort(key=lambda entry: (str(entry["date"]), str(entry["code"])))

    def total(statuses: tuple[str, ...], key: str) -> int:
        return sum(int(entry[key] or 0) for entry in entries if entry["status"] in statuses)

    invoiced = total(("invoiced",), "invoiced_cents")
    return {
        "contract": contract_code,
        "from": start,
        "to": end,
        "count": len(entries),
        "delivered_kg_milli": total(("delivered", "invoiced"), "quantity_kg_milli"),
        "scheduled_kg_milli": total(("scheduled",), "quantity_kg_milli"),
        "cancelled_kg_milli": total(("cancelled",), "quantity_kg_milli"),
        "invoiced_cents": invoiced,
        "invoiced_usd": format_cents(invoiced),
        "delivered_value_cents": total(("delivered", "invoiced"), "amount_cents"),
        "entries": entries,
    }


def fulfilment_history(store: Store, *, contract_code: str, through: str | None = None) -> Payload:
    """Month-by-month take-or-pay history across the contract term.

    Months run from the contract start month to ``through`` (default:
    the last month inside the term); liability accumulates per month
    because over-delivery never offsets another month's shortfall.
    """
    contract = offtake.contract_row(store, contract_code)
    start = parse_day(str(contract["starts_on"]), "starts_on").replace(day=1)
    end = parse_day(str(contract["ends_on"]), "ends_on")
    last = add_months(end.replace(day=1), -1) if end.day == 1 else end.replace(day=1)
    if through is not None:
        through_start, _ = parse_month(through, "through")
        last = min(last, through_start)
    months: list[Payload] = []
    cursor = start
    while cursor <= last:
        period = cursor.strftime("%Y-%m")
        figures = offtake.period_fulfilment(store, contract, period)
        months.append(
            {
                "period": period,
                **figures,
                "shortfall": int(figures["shortfall_kg_milli"] or 0) > 0,
            }
        )
        cursor = add_months(cursor, 1)
    liability = sum(int(row["shortfall_liability_cents"] or 0) for row in months)
    return {
        "contract": contract_code,
        "counterparty": contract["counterparty"],
        "site": contract["site_code"],
        "contract_status": contract["status"],
        "through": through,
        "month_count": len(months),
        "shortfall_months": sum(1 for row in months if row["shortfall"]),
        "delivered_kg_milli": sum(int(row["delivered_kg_milli"] or 0) for row in months),
        "shortfall_kg_milli": sum(int(row["shortfall_kg_milli"] or 0) for row in months),
        "shortfall_liability_cents": liability,
        "shortfall_liability_usd": format_cents(liability),
        "months": months,
    }
