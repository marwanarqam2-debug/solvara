"""Direct-use heat reporting: wells, cascades, contracts, compliance.

Each report derives from the same presenters ``show`` uses, so a
report row and a shown entity can never disagree, and carries the
negative flag the CLI exits 1 on: an active production well with
no active exchanger, serious verified scaling, a broken cascade
chain, draft deliveries or a finished contract short of its
minimum take, and stale or high-risk scaling surveillance.
"""

from __future__ import annotations

from solvara import entity, sites
from solvara.geoheat_contracts import list_contracts
from solvara.geoheat_exchangers import exchanger_row
from solvara.geoheat_loads import list_links, list_loads
from solvara.geoheat_ops import list_reinjections, list_scaling, scaling_risk
from solvara.geoheat_wells import list_wells
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp


def well_report(store: Store, *, site_code: str | None = None, as_of: str | None = None) -> Payload:
    sites.require_site_filter(store, site_code)
    rows: list[Payload] = []
    for w in list_wells(store, site_code=site_code):
        latest_index = w["latest_scaling_index_milli"]
        serious = latest_index is not None and int(latest_index) >= 500
        stranded = (
            w["kind"] == "production"
            and w["status"] == "active"
            and int(w["active_exchangers"]) == 0
        )
        rows.append(
            {
                "well": w["code"],
                "site": w["site"],
                "kind": w["kind"],
                "status": w["status"],
                "thermal_capacity_w": w["thermal_capacity_w"],
                "capacity_claimed_bp": w["capacity_claimed_bp"],
                "active_exchangers": w["active_exchangers"],
                "active_loads": w["active_loads"],
                "latest_scaling_index_milli": latest_index,
                "serious_scaling": serious,
                "stranded": stranded,
            }
        )
    concern = any(bool(r["serious_scaling"]) or bool(r["stranded"]) for r in rows)
    active = [r for r in rows if r["status"] == "active" and r["kind"] == "production"]
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "well_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "production_capacity_w": entity.total_of(active, "thermal_capacity_w"),
        "serious_scaling_count": entity.count_flag(rows, "serious_scaling"),
        "stranded_count": entity.count_flag(rows, "stranded"),
        "has_well_concern": concern,
        "wells": rows,
    }


def cascade_report(
    store: Store, *, exchanger_code: str | None = None, as_of: str | None = None
) -> Payload:
    if exchanger_code is not None:
        exchanger_row(store, exchanger_code)
    loads = list_loads(store, exchanger_code=exchanger_code)
    links = list_links(store, exchanger_code=exchanger_code)
    active_links = [link for link in links if link["status"] == "active"]
    rows: list[Payload] = []
    for load in loads:
        broken = (
            load["status"] == "active"
            and int(load["cascade_order"]) > 1
            and int(load["active_upstream_links"]) == 0
            and any(
                other["exchanger"] == load["exchanger"]
                and int(other["cascade_order"]) < int(load["cascade_order"])
                and other["status"] == "active"
                for other in loads
            )
        )
        rows.append(
            {
                "load": load["code"],
                "exchanger": load["exchanger"],
                "kind": load["kind"],
                "cascade_order": load["cascade_order"],
                "status": load["status"],
                "design_supply_tenths_c": load["design_supply_tenths_c"],
                "design_return_tenths_c": load["design_return_tenths_c"],
                "peak_thermal_w": load["peak_thermal_w"],
                "active_contracted_w": load["active_contracted_w"],
                "confirmed_heat_wh": load["confirmed_heat_wh"],
                "broken_chain": broken,
            }
        )
    by_kind = entity.grouped_rows(
        [r for r in rows if r["status"] == "active"],
        "kind",
        lambda group: {
            "loads": len(group),
            "peak_thermal_w": entity.total_of(group, "peak_thermal_w"),
            "confirmed_heat_wh": entity.total_of(group, "confirmed_heat_wh"),
        },
    )
    concern = any(bool(r["broken_chain"]) for r in rows)
    return {
        "as_of": day_or_today(as_of, "as_of"),
        "load_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "active_link_count": len(active_links),
        "broken_chain_count": entity.count_flag(rows, "broken_chain"),
        "confirmed_heat_wh": entity.total_of(rows, "confirmed_heat_wh"),
        "has_cascade_concern": concern,
        "loads": rows,
        "by_kind": by_kind,
    }


def contract_report(
    store: Store, *, load_code: str | None = None, as_of: str | None = None
) -> Payload:
    day = day_or_today(as_of, "as_of")
    rows: list[Payload] = []
    for c in list_contracts(store, load_code=load_code):
        finished = c["status"] in ("expired", "terminated") or str(c["ends_on"]) <= day
        short = finished and int(c["min_take_shortfall_wh"]) > 0
        rows.append(
            {
                "contract": c["code"],
                "load": c["load"],
                "load_kind": c["load_kind"],
                "customer": c["customer"],
                "status": c["status"],
                "starts_on": c["starts_on"],
                "ends_on": c["ends_on"],
                "contracted_thermal_w": c["contracted_thermal_w"],
                "confirmed_heat_wh": c["confirmed_heat_wh"],
                "confirmed_value_cents": c["confirmed_value_cents"],
                "min_take_fulfilment_bp": c["min_take_fulfilment_bp"],
                "draft_deliveries": c["draft_deliveries"],
                "below_min_days": c["below_min_days"],
                "min_take_short": short,
            }
        )
    drafts = entity.total_of(rows, "draft_deliveries")
    concern = drafts > 0 or any(bool(r["min_take_short"]) for r in rows)
    return {
        "as_of": day,
        "contract_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "confirmed_heat_wh": entity.total_of(rows, "confirmed_heat_wh"),
        "confirmed_value_cents": entity.total_of(rows, "confirmed_value_cents"),
        "draft_deliveries": drafts,
        "below_min_days": entity.total_of(rows, "below_min_days"),
        "min_take_short_count": entity.count_flag(rows, "min_take_short"),
        "has_contract_concern": concern,
        "contracts": rows,
    }


def compliance_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = day_or_today(as_of, "as_of")
    wells = list_wells(store, site_code=site_code)
    samples = [
        s
        for s in list_scaling(store, site_code=site_code)
        if s["status"] == "verified" and str(s["sampled_on"]) <= day
    ]
    latest: dict[str, Payload] = {}
    for entry in samples:
        latest[str(entry["well"])] = entry
    rows: list[Payload] = []
    for w in wells:
        if w["status"] == "retired":
            continue
        sample: Payload | None = latest.get(str(w["code"]))
        age = (
            None if sample is None else (parse_day(day) - parse_day(str(sample["sampled_on"]))).days
        )
        risk = None if sample is None else scaling_risk(int(sample["scaling_index_milli"]))
        stale = w["status"] == "active" and (age is None or age > 90)
        rows.append(
            {
                "well": w["code"],
                "site": w["site"],
                "kind": w["kind"],
                "status": w["status"],
                "latest_sample_on": None if sample is None else sample["sampled_on"],
                "sample_age_days": age,
                "scaling_risk": risk,
                "stale_scaling": stale,
                "verified_reinjected_milli_m3": w["verified_reinjected_milli_m3"],
            }
        )
    reinjections = [
        r
        for r in list_reinjections(store, site_code=site_code)
        if r["status"] == "verified" and str(r["recorded_on"]) <= day
    ]
    volume = entity.total_of(reinjections, "volume_milli_m3")
    serious = sum(1 for r in rows if r["scaling_risk"] in ("high", "critical"))
    stale_count = entity.count_flag(rows, "stale_scaling")
    return {
        "as_of": day,
        "well_count": len(rows),
        "verified_samples": len(samples),
        "serious_scaling_count": serious,
        "stale_scaling_count": stale_count,
        "verified_reinjections": len(reinjections),
        "verified_reinjected_milli_m3": volume,
        "mean_reinjection_share_bp": ratio_bp(
            sum(int(r["reinjection_share_bp"] or 0) for r in reinjections),
            len(reinjections) * 10000,
        )
        if reinjections
        else None,
        "has_compliance_concern": serious > 0 or stale_count > 0,
        "wells": rows,
    }
