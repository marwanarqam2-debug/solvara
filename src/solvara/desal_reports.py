"""Desalination reporting: plants, production and offtake.

Each report derives from the same presenters ``show`` uses and
carries the negative flag the CLI exits 1 on: verified product
quality failures, production days over the specific-energy target
or under the recovery target, draft production still unconfirmed,
or an active offtake with no confirmed delivery.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.desal_energy import list_production
from solvara.desal_offtake import list_offtakes
from solvara.desal_plants import list_plants, plant_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, day_window
from solvara.units import half_up_div, ratio_bp


def plant_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    rows: list[Payload] = [
        {
            "plant": p["code"],
            "site": p["site"],
            "kind": p["kind"],
            "status": p["status"],
            "design_capacity_m3_day": p["design_capacity_m3_day"],
            "train_cover_bp": p["train_cover_bp"],
            "active_trains": p["active_trains"],
            "storage_fill_bp": p["storage_fill_bp"],
            "contracted_bp": p["contracted_bp"],
            "quality_failures": p["quality_failures"],
        }
        for p in list_plants(store, site_code=site_code)
    ]
    concern = any(
        int(r["quality_failures"]) > 0 or (r["status"] == "active" and int(r["active_trains"]) == 0)
        for r in rows
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "plant_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "design_capacity_m3_day": entity.total_of(rows, "design_capacity_m3_day"),
        "active_trains": entity.total_of(rows, "active_trains"),
        "quality_failures": entity.total_of(rows, "quality_failures"),
        "has_plant_concern": concern,
        "plants": rows,
    }


def production_report(
    store: Store,
    *,
    plant_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    if plant_code is not None:
        plant_row(store, plant_code)
    start, end = day_window(from_on, to_on)
    records = [
        r
        for r in list_production(store, plant_code=plant_code)
        if (start is None or str(r["period_on"]) >= start)
        and (end is None or str(r["period_on"]) <= end)
    ]
    confirmed = [r for r in records if r["status"] in ("confirmed", "locked")]
    feed = entity.total_of(confirmed, "feed_milli_m3")
    permeate = entity.total_of(confirmed, "permeate_milli_m3")
    energy = entity.total_of(confirmed, "energy_wh")
    renewable = entity.total_of(confirmed, "renewable_wh")
    rows: list[Payload] = [
        {
            "plant": plant,
            "days": len(days),
            "permeate_milli_m3": entity.total_of(days, "permeate_milli_m3"),
            "recovery_bp": ratio_bp(
                entity.total_of(days, "permeate_milli_m3"),
                entity.total_of(days, "feed_milli_m3"),
            ),
            "sec_milli_kwh_m3": (
                half_up_div(
                    entity.total_of(days, "energy_wh") * 1000,
                    entity.total_of(days, "permeate_milli_m3"),
                )
                if entity.total_of(days, "permeate_milli_m3")
                else None
            ),
            "renewable_share_bp": ratio_bp(
                entity.total_of(days, "renewable_wh"),
                entity.total_of(days, "energy_wh"),
            ),
        }
        for plant, days in sorted(
            {
                str(r["plant"]): [x for x in confirmed if x["plant"] == r["plant"]]
                for r in confirmed
            }.items()
        )
    ]
    drafts = entity.count_where(records, "status", "draft")
    over_sec = sum(1 for r in confirmed if r["sec_over_target"])
    under_recovery = sum(
        1
        for r in confirmed
        if r["recovery_vs_target_bp"] is not None and int(r["recovery_vs_target_bp"]) < 0
    )
    return {
        "from_on": start,
        "to_on": end,
        "confirmed_count": len(confirmed),
        "draft_count": drafts,
        "feed_milli_m3": feed,
        "permeate_milli_m3": permeate,
        "brine_milli_m3": entity.total_of(confirmed, "brine_milli_m3"),
        "energy_wh": energy,
        "renewable_wh": renewable,
        "recovery_bp": ratio_bp(permeate, feed),
        "sec_milli_kwh_m3": half_up_div(energy * 1000, permeate) if permeate else None,
        "renewable_share_bp": ratio_bp(renewable, energy),
        "over_sec_count": over_sec,
        "under_recovery_count": under_recovery,
        "has_production_concern": bool(drafts or over_sec or under_recovery),
        "plants": rows,
    }


def offtake_report(
    store: Store, *, plant_code: str | None = None, as_of: str | None = None
) -> Payload:
    if plant_code is not None:
        plant_row(store, plant_code)
    rows: list[Payload] = [
        {
            "offtake": o["code"],
            "plant": o["plant"],
            "buyer": o["buyer"],
            "status": o["status"],
            "contracted_m3_day": o["contracted_m3_day"],
            "delivered_milli_m3": o["delivered_milli_m3"],
            "delivered_bp": o["delivered_bp"],
            "delivered_value_cents": o["delivered_value_cents"],
        }
        for o in list_offtakes(store, plant_code=plant_code)
    ]
    concern = any(r["status"] == "active" and int(r["delivered_milli_m3"]) == 0 for r in rows)
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "offtake_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "contracted_m3_day": entity.total_of(
            [r for r in rows if r["status"] == "active"], "contracted_m3_day"
        ),
        "delivered_milli_m3": entity.total_of(rows, "delivered_milli_m3"),
        "delivered_value_cents": entity.total_of(rows, "delivered_value_cents"),
        "has_offtake_concern": concern,
        "offtakes": rows,
    }
