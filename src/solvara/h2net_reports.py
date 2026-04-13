"""Hydrogen network reporting: pipelines, caverns and capacity.

Each report derives from the same presenters ``show`` uses, so a
report row and a shown entity can never disagree, and carries the
negative flag the CLI exits 1 on: linepack outside its band,
purity off specification, serious open leaks, caverns below
cushion, or bookings expiring inside the warning window with
nominations still open.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.h2net_capacity import list_bookings, list_nominations
from solvara.h2net_cavern import list_caverns
from solvara.h2net_pipeline import list_pipelines
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.validity import horizon_day


def pipeline_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    rows: list[Payload] = [
        {
            "pipeline": p["code"],
            "site": p["site"],
            "status": p["status"],
            "active_segments": p["active_segments"],
            "segment_cover_bp": p["segment_cover_bp"],
            "firm_booked_bp": p["firm_booked_bp"],
            "latest_linepack_grams": p["latest_linepack_grams"],
            "linepack_within_band": p["linepack_within_band"],
            "latest_purity_bp": p["latest_purity_bp"],
            "purity_meets_spec": p["purity_meets_spec"],
            "open_leaks": p["open_leaks"],
            "serious_leaks": p["serious_leaks"],
        }
        for p in list_pipelines(store, site_code=site_code)
    ]
    concern = any(
        r["linepack_within_band"] is False
        or r["purity_meets_spec"] is False
        or int(r["serious_leaks"]) > 0
        for r in rows
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "pipeline_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "open_leaks": entity.total_of(rows, "open_leaks"),
        "serious_leaks": entity.total_of(rows, "serious_leaks"),
        "off_spec_count": sum(1 for r in rows if r["purity_meets_spec"] is False),
        "linepack_out_of_band_count": sum(1 for r in rows if r["linepack_within_band"] is False),
        "has_pipeline_concern": concern,
        "pipelines": rows,
    }


def cavern_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    rows: list[Payload] = [
        {
            "cavern": c["code"],
            "site": c["site"],
            "pipeline": c["pipeline"],
            "status": c["status"],
            "inventory_grams": c["inventory_grams"],
            "working_inventory_grams": c["working_inventory_grams"],
            "fill_bp": c["fill_bp"],
            "working_fill_bp": c["working_fill_bp"],
            "below_cushion": c["below_cushion"],
            "draft_moves": c["draft_moves"],
            "open_leaks": c["open_leaks"],
            "serious_leaks": c["serious_leaks"],
        }
        for c in list_caverns(store, site_code=site_code)
    ]
    concern = any(
        (r["status"] == "active" and bool(r["below_cushion"])) or int(r["serious_leaks"]) > 0
        for r in rows
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "cavern_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "inventory_grams": entity.total_of(rows, "inventory_grams"),
        "working_inventory_grams": entity.total_of(rows, "working_inventory_grams"),
        "below_cushion_count": entity.count_flag(rows, "below_cushion"),
        "draft_moves": entity.total_of(rows, "draft_moves"),
        "open_leaks": entity.total_of(rows, "open_leaks"),
        "has_cavern_concern": concern,
        "caverns": rows,
    }


def capacity_report(store: Store, *, as_of: str | None = None) -> Payload:
    day = day_or_today(as_of, "as_of")
    horizon = horizon_day(parse_day(day), 30).isoformat()
    rows: list[Payload] = []
    for b in list_bookings(store):
        expiring = b["status"] == "active" and day <= str(b["ends_on"]) <= horizon
        rows.append(
            {
                "booking": b["code"],
                "pipeline": b["pipeline"],
                "shipper": b["shipper"],
                "kind": b["kind"],
                "status": b["status"],
                "capacity_grams_per_day": b["capacity_grams_per_day"],
                "ends_on": b["ends_on"],
                "expiring_within_30d": expiring,
                "value_cents": b["value_cents"],
                "confirmed_grams": b["confirmed_grams"],
                "confirmed_bp_of_contract": b["confirmed_bp_of_contract"],
                "open_nominations": b["open_nominations"],
            }
        )
    nominations = list_nominations(store)
    concern = any(bool(r["expiring_within_30d"]) and int(r["open_nominations"]) > 0 for r in rows)
    return {
        "as_of": day,
        "booking_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "firm_active_grams_per_day": sum(
            int(r["capacity_grams_per_day"])
            for r in rows
            if r["status"] == "active" and r["kind"] == "firm"
        ),
        "value_cents": entity.total_of(rows, "value_cents"),
        "confirmed_grams": entity.total_of(rows, "confirmed_grams"),
        "expiring_within_30d_count": entity.count_flag(rows, "expiring_within_30d"),
        "open_nominations": sum(1 for n in nominations if n["status"] in ("draft", "submitted")),
        "confirmed_nominations": entity.count_where(nominations, "status", "confirmed"),
        "rejected_nominations": entity.count_where(nominations, "status", "rejected"),
        "has_capacity_concern": concern,
        "bookings": rows,
    }
