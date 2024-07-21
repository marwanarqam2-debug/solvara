"""Floating-solar reporting: reservoirs, arrays and generation.

Each report derives from the same presenters ``show`` uses, so a
report row and a shown entity can never disagree, and carries the
negative flag the CLI exits 1 on: a verified water level outside
its band, serious open biofouling, an active array left without an
active mooring or inverter cover, or draft generation still
unconfirmed inside the window.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.fpv_arrays import list_arrays
from solvara.fpv_generation import list_generation
from solvara.fpv_reservoirs import list_reservoirs, reservoir_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, day_window
from solvara.units import ratio_bp


def reservoir_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    rows: list[Payload] = [
        {
            "reservoir": r["code"],
            "site": r["site"],
            "kind": r["kind"],
            "status": r["status"],
            "coverage_bp": r["coverage_bp"],
            "max_coverage_bp": r["max_coverage_bp"],
            "active_arrays": r["active_arrays"],
            "rated_power_w": r["rated_power_w"],
            "latest_level_milli_m": r["latest_level_milli_m"],
            "level_within_band": r["level_within_band"],
            "serious_fouling": r["serious_fouling"],
        }
        for r in list_reservoirs(store, site_code=site_code)
    ]
    concern = any(
        r["level_within_band"] is False or int(r["serious_fouling"]) > 0 for r in rows
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "reservoir_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "rated_power_w": entity.total_of(rows, "rated_power_w"),
        "active_arrays": entity.total_of(rows, "active_arrays"),
        "level_out_of_band_count": sum(
            1 for r in rows if r["level_within_band"] is False
        ),
        "serious_fouling": entity.total_of(rows, "serious_fouling"),
        "has_reservoir_concern": concern,
        "reservoirs": rows,
    }


def array_report(
    store: Store, *, reservoir_code: str | None = None, as_of: str | None = None
) -> Payload:
    if reservoir_code is not None:
        reservoir_row(store, reservoir_code)
    rows: list[Payload] = []
    for a in list_arrays(store, reservoir_code=reservoir_code):
        unmoored = a["status"] == "active" and int(a["active_moorings"]) == 0
        uncovered = a["status"] == "active" and int(a["inverter_capacity_w"]) == 0
        rows.append(
            {
                "array": a["code"],
                "reservoir": a["reservoir"],
                "status": a["status"],
                "rated_power_w": a["rated_power_w"],
                "inverter_cover_bp": a["inverter_cover_bp"],
                "active_moorings": a["active_moorings"],
                "unmoored": unmoored,
                "inverter_uncovered": uncovered,
                "serious_fouling": a["serious_fouling"],
                "generated_wh": a["generated_wh"],
                "generation_days": a["generation_days"],
            }
        )
    concern = any(
        bool(r["unmoored"])
        or bool(r["inverter_uncovered"])
        or int(r["serious_fouling"]) > 0
        for r in rows
    )
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "array_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "rated_power_w": sum(
            int(r["rated_power_w"]) for r in rows if r["status"] == "active"
        ),
        "generated_wh": entity.total_of(rows, "generated_wh"),
        "unmoored_count": entity.count_flag(rows, "unmoored"),
        "serious_fouling": entity.total_of(rows, "serious_fouling"),
        "has_array_concern": concern,
        "arrays": rows,
    }


def generation_report(
    store: Store,
    *,
    array_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    start, end = day_window(from_on, to_on)
    records = [
        r
        for r in list_generation(store, array_code=array_code)
        if (start is None or str(r["period_on"]) >= start)
        and (end is None or str(r["period_on"]) <= end)
    ]
    confirmed = [r for r in records if r["status"] in ("confirmed", "locked")]
    generated = entity.total_of(confirmed, "generated_wh")
    exported = entity.total_of(confirmed, "exported_wh")
    rated_days = sum(int(r["array_rated_power_w"]) * 24 for r in confirmed)
    rows = entity.grouped_rows(
        confirmed,
        "array",
        lambda group: {
            "days": len(group),
            "generated_wh": entity.total_of(group, "generated_wh"),
            "exported_wh": entity.total_of(group, "exported_wh"),
            "capacity_factor_bp": ratio_bp(
                entity.total_of(group, "generated_wh"),
                sum(int(r["array_rated_power_w"]) * 24 for r in group),
            ),
        },
    )
    drafts = entity.count_where(records, "status", "draft")
    return {
        "from": start,
        "to": end,
        "record_count": len(records),
        "confirmed_count": len(confirmed),
        "draft_count": drafts,
        "generated_wh": generated,
        "exported_wh": exported,
        "house_load_wh": generated - exported,
        "export_share_bp": ratio_bp(exported, generated),
        "capacity_factor_bp": ratio_bp(generated, rated_days),
        "has_generation_concern": drafts > 0,
        "arrays": rows,
    }
