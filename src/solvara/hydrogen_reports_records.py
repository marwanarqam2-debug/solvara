"""Hydrogen reports: summary, fulfilment, inventory, outliers, ledger.

Split from ``hydrogen_reports`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``hydrogen_reports``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, hydrogen, hydrogen_storage, offtake, offtake_deliveries
from solvara.render import Payload
from solvara.sites import check_site_filter, require_site_filter
from solvara.store import Store
from solvara.timeutil import parse_month
from solvara.units import format_cents, format_milliunits, ratio_bp

COUNTED_STATUSES = ("confirmed", "locked")


def _counted_production(
    store: Store, site_code: str | None, electrolyser_code: str | None
) -> list[Payload]:
    rows = hydrogen.list_production(store, site_code=site_code, electrolyser_code=electrolyser_code)
    return [row for row in rows if row["status"] in COUNTED_STATUSES]


def _production_totals(rows: list[Payload]) -> dict[str, int | None]:
    kg = entity.total_of(rows, "hydrogen_kg_milli")
    kwh = entity.total_of(rows, "electricity_kwh")
    return {
        "records": len(rows),
        "hydrogen_kg_milli": kg,
        "electricity_kwh": kwh,
        "water_litres": entity.total_of(rows, "water_litres"),
        "specific_milli_kwh_per_kg": hydrogen.specific_milli(kwh, kg) if kg else None,
    }


def hydrogen_summary(
    store: Store, *, site_code: str | None = None, electrolyser_code: str | None = None
) -> Payload:
    """Production totals, monthly trend and inventory by site."""
    require_site_filter(store, site_code)
    check_site_filter(store, site_code)
    if electrolyser_code is not None:
        hydrogen.electrolyser_row(store, electrolyser_code)
    counted = _counted_production(store, site_code, electrolyser_code)
    drafts = [
        row
        for row in hydrogen.list_production(
            store, site_code=site_code, electrolyser_code=electrolyser_code, status="draft"
        )
    ]
    trend = entity.grouped_rows(
        [{**row, "period": str(row["period_on"])[:7]} for row in counted],
        "period",
        lambda rows: dict(_production_totals(rows)),
    )

    def unit_totals(rows: list[Payload]) -> dict[str, object]:
        unit = hydrogen.get_electrolyser(store, str(rows[0]["electrolyser"]))
        return {
            "site": unit["site"],
            "technology": unit["technology"],
            "status": unit["status"],
            "expected_specific_milli_kwh_per_kg": unit["expected_specific_milli_kwh_per_kg"],
            **_production_totals(rows),
        }

    unit_rows = entity.grouped_rows(counted, "electrolyser", unit_totals)

    def site_totals(rows: list[Payload]) -> dict[str, object]:
        capacity = entity.total_of(rows, "capacity_kg_milli")
        inventory = entity.total_of(rows, "inventory_kg_milli")
        return {
            "fill_bp": ratio_bp(inventory, capacity),
            "headroom_kg_milli": capacity - inventory,
            "inventory_kg": format_milliunits(inventory),
            "inventory_kg_milli": inventory,
            "capacity_kg_milli": capacity,
            "storage_count": len(rows),
        }

    site_rows = entity.grouped_rows(
        hydrogen_storage.list_storage(store, site_code=site_code), "site", site_totals
    )
    overall = _production_totals(counted)
    return {
        "site": site_code,
        "electrolyser": electrolyser_code,
        **overall,
        "hydrogen_kg": format_milliunits(int(overall["hydrogen_kg_milli"] or 0)),
        "draft_records": len(drafts),
        "draft_hydrogen_kg_milli": entity.total_of(drafts, "hydrogen_kg_milli"),
        "inventory_kg_milli": entity.total_of(site_rows, "inventory_kg_milli"),
        "capacity_kg_milli": entity.total_of(site_rows, "capacity_kg_milli"),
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
        for row in offtake_deliveries.list_deliveries(store, contract_code=contract_code)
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
