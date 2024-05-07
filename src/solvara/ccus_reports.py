"""CCUS reporting: capture, storage, transport, credits and MRV.

Each report derives from the same presenters ``show`` uses, so a
report row and a shown entity can never disagree, and carries the
negative flag the CLI exits 1 on.
"""

from __future__ import annotations

from solvara import ccus_capture as capture
from solvara import ccus_credits as credits
from solvara import ccus_storage as storage
from solvara import ccus_transport as transport
from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today


def capture_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    units = capture.list_units(store, site_code=site_code)
    rows: list[Payload] = [
        {
            "unit": u["code"],
            "site": u["site"],
            "status": u["status"],
            "captured_grams": u["captured_grams"],
            "capture_rate_bp": u["capture_rate_bp"],
            "capture_target_bp": u["capture_target_bp"],
            "meets_target": u["meets_target"],
            "below_reorder_count": u["below_reorder_count"],
            "draft_record_count": u["draft_record_count"],
        }
        for u in units
    ]
    concern = any(
        (r["status"] == "active" and r["capture_rate_bp"] is not None and not r["meets_target"])
        or int(r["below_reorder_count"]) > 0  # type: ignore[arg-type]
        for r in rows
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "unit_count": len(rows),
        "captured_grams": entity.total_of(rows, "captured_grams"),
        "below_reorder_count": entity.total_of(rows, "below_reorder_count"),
        "draft_record_count": entity.total_of(rows, "draft_record_count"),
        "has_capture_concern": concern,
        "units": rows,
    }


def storage_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    rows: list[Payload] = []
    for s in storage.list_storage(store, site_code=site_code):
        monitors = storage.list_monitors(store, storage_code=str(s["code"]))
        rows.append(
            {
                "storage": s["code"],
                "site": s["site"],
                "status": s["status"],
                "stored_grams": s["stored_grams"],
                "fill_bp": s["fill_bp"],
                "headroom_grams": s["headroom_grams"],
                "open_leakage_events": s["open_leakage_events"],
                "open_serious_leaks": s["open_serious_leaks"],
                "overdue_monitors": entity.count_flag(monitors, "overdue"),
                "pressure_exceedances": entity.count_flag(monitors, "pressure_exceedance"),
            }
        )
    concern = any(
        int(r["open_serious_leaks"]) > 0  # type: ignore[arg-type]
        or int(r["pressure_exceedances"]) > 0  # type: ignore[arg-type]
        or int(r["overdue_monitors"]) > 0  # type: ignore[arg-type]
        for r in rows
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "storage_count": len(rows),
        "stored_grams": entity.total_of(rows, "stored_grams"),
        "open_leakage_events": entity.total_of(rows, "open_leakage_events"),
        "has_storage_concern": concern,
        "storage_sites": rows,
    }


def transport_report(store: Store, *, as_of: str | None = None) -> Payload:
    rows: list[Payload] = [
        {
            "route": r["code"],
            "kind": r["kind"],
            "storage": r["storage"],
            "status": r["status"],
            "shipped_grams": r["shipped_grams"],
            "delivered_grams": r["delivered_grams"],
            "loss_bp": r["loss_bp"],
            "loss_target_bp": r["loss_target_bp"],
            "loss_above_target": r["loss_above_target"],
            "in_transit_count": r["in_transit_count"],
            "rejected_count": r["rejected_count"],
            "tariff_value_cents": r["tariff_value_cents"],
        }
        for r in transport.list_routes(store)
    ]
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "route_count": len(rows),
        "delivered_grams": entity.total_of(rows, "delivered_grams"),
        "in_transit_count": entity.total_of(rows, "in_transit_count"),
        "tariff_value_cents": entity.total_of(rows, "tariff_value_cents"),
        "has_transport_concern": any(
            bool(r["loss_above_target"]) or int(r["rejected_count"]) > 0  # type: ignore[arg-type]
            for r in rows
        ),
        "routes": rows,
    }


def credit_report(store: Store, *, as_of: str | None = None) -> Payload:
    day = day_or_today(as_of, "as_of")
    rows: list[Payload] = [
        {
            "credit": c["code"],
            "kind": c["kind"],
            "vintage_year": c["vintage_year"],
            "status": c["status"],
            "available_grams": c["available_grams"],
            "surrendered_grams": c["surrendered_grams"],
            "sold_grams": c["sold_grams"],
            "value_cents": c["value_cents"],
            "expires_on": c["expires_on"],
            "expired": str(c["expires_on"]) < day and int(c["available_grams"]) > 0,  # type: ignore[arg-type]
        }
        for c in credits.list_credits(store)
    ]
    mrv_rows: list[Payload] = [
        {
            "mrv": m["code"],
            "storage": m["storage"],
            "period": m["period"],
            "status": m["status"],
            "variance_bp": m["variance_bp"],
            "within_tolerance": m["within_tolerance"],
        }
        for m in credits.list_mrv(store)
    ]
    return {
        "as_of": day,
        "credit_count": len(rows),
        "available_grams": entity.total_of(rows, "available_grams"),
        "surrendered_grams": entity.total_of(rows, "surrendered_grams"),
        "sold_grams": entity.total_of(rows, "sold_grams"),
        "value_cents": entity.total_of(rows, "value_cents"),
        "mrv_count": len(mrv_rows),
        "has_credit_concern": any(bool(r["expired"]) for r in rows)
        or any(not r["within_tolerance"] for r in mrv_rows),
        "credits": rows,
        "mrv_reports": mrv_rows,
    }
