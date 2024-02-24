"""District heating reporting: networks, losses, metering, supply.

Reports read the same derived figures the registers present, so a
report can never disagree with ``show``. Bad news exits 1: an
active network whose active sources cannot cover its contracted
substations, confirmed daily losses above the network loss target,
faulty meters or unverified readings, and a seasonal plan whose
forecast peak is not servable.
"""

from __future__ import annotations

from solvara import dh_meters, dh_ops, dh_supply, entity, sites, validate
from solvara import district_heat as dh
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_window, now_utc, parse_day
from solvara.units import format_kwh, mean_int, ratio_bp


def network_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Per-network contracted, source-cover and storage position."""
    sites.require_site_filter(store, site_code)
    day = parse_day(as_of, "as_of").isoformat() if as_of else now_utc().date().isoformat()
    networks = dh.list_networks(store, site_code=site_code)
    rows: list[Payload] = []
    shortfall: list[str] = []
    for network in networks:
        concern = bool(
            network["status"] == "active"
            and int(network["source_capacity_w"]) < int(network["contracted_w"])
        )
        if concern:
            shortfall.append(str(network["code"]))
        rows.append(
            {
                "network": network["code"],
                "site": network["site"],
                "status": network["status"],
                "generation": network["generation"],
                "capacity_w": network["capacity_w"],
                "contracted_w": network["contracted_w"],
                "contracted_bp": network["contracted_bp"],
                "source_capacity_w": network["source_capacity_w"],
                "source_cover_bp": network["source_cover_bp"],
                "waste_heat_share_bp": network["waste_heat_share_bp"],
                "storage_fill_bp": network["storage_fill_bp"],
                "open_isolations": network["open_isolations"],
                "cover_concern": concern,
            }
        )
    return {
        "as_of": day,
        "network_count": len(rows),
        "active_count": entity.count_where(rows, "status", "active"),
        "capacity_w": entity.total_of(rows, "capacity_w"),
        "contracted_w": entity.total_of(rows, "contracted_w"),
        "source_capacity_w": entity.total_of(rows, "source_capacity_w"),
        "cover_shortfall_networks": shortfall,
        "has_cover_shortfall": bool(shortfall),
        "networks": rows,
    }


def loss_report(
    store: Store,
    *,
    network_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Confirmed daily losses against each network's loss target."""
    if network_code is not None:
        dh.network_row(store, network_code)
    start, end = day_window(from_on, to_on)
    network_filter = validate.optional_code(network_code, "network")
    records = [
        r
        for r in dh_ops.list_daily(store, network_code=network_code)
        if r["status"] in ("confirmed", "locked")
        and (start is None or str(r["period_on"]) >= start)
        and (end is None or str(r["period_on"]) <= end)
    ]
    by_network = entity.grouped_rows(
        records,
        "network",
        lambda group: {
            "days": len(group),
            "supplied_wh": entity.total_of(group, "supplied_wh"),
            "delivered_wh": entity.total_of(group, "delivered_wh"),
            "loss_wh": entity.total_of(group, "loss_wh"),
            "loss_bp": ratio_bp(
                entity.total_of(group, "loss_wh"), entity.total_of(group, "supplied_wh")
            ),
            "loss_target_bp": group[0]["loss_target_bp"],
            "days_above_target": entity.count_flag(group, "loss_above_target"),
            "peak_w": max(int(r["peak_w"]) for r in group),
            "mean_delta_tenths_c": mean_int([int(r["delta_tenths_c"]) for r in group]),
        },
    )
    for row in by_network:
        row["above_target"] = bool(
            row["loss_bp"] is not None and int(row["loss_bp"]) > int(row["loss_target_bp"])
        )
    supplied = entity.total_of(records, "supplied_wh")
    loss = entity.total_of(records, "loss_wh")
    above = [str(r["network"]) for r in by_network if r["above_target"]]
    return {
        "network": network_filter,
        "from": start,
        "to": end,
        "record_count": len(records),
        "supplied_wh": supplied,
        "supplied_kwh": format_kwh(supplied),
        "delivered_wh": entity.total_of(records, "delivered_wh"),
        "loss_wh": loss,
        "loss_kwh": format_kwh(loss),
        "loss_bp": ratio_bp(loss, supplied),
        "days_above_target": entity.count_flag(records, "loss_above_target"),
        "above_target_networks": above,
        "has_loss_concern": bool(above),
        "by_network": by_network,
    }


def metering_report(store: Store, *, network_code: str | None = None) -> Payload:
    """Meter health and verified delivered heat by network."""
    if network_code is not None:
        dh.network_row(store, network_code)
    meters = dh_meters.list_meters(store, network_code=network_code)
    readings = dh_meters.list_readings(store, network_code=network_code)
    verified = [r for r in readings if r["status"] == "verified" and r["delta_wh"] is not None]
    by_network = entity.grouped_rows(
        [
            {
                "network": m["network"],
                "meters": 1,
                "faulty": 1 if m["status"] == "faulty" else 0,
                "unverified": int(m["unverified_count"]),
            }
            for m in meters
        ],
        "network",
        lambda group: {
            "meters": entity.total_of(group, "meters"),
            "faulty": entity.total_of(group, "faulty"),
            "unverified_readings": entity.total_of(group, "unverified"),
        },
    )
    delivered = entity.total_of(verified, "delta_wh")
    value = entity.total_of(verified, "value_cents")
    faulty = [str(m["code"]) for m in meters if m["status"] == "faulty"]
    unverified = entity.total_of(meters, "unverified_count")
    return {
        "network": validate.optional_code(network_code, "network"),
        "meter_count": len(meters),
        "active_count": entity.count_where(meters, "status", "active"),
        "faulty_meters": faulty,
        "faulty_count": len(faulty),
        "reading_count": len(readings),
        "verified_count": entity.count_where(readings, "status", "verified"),
        "unverified_count": unverified,
        "verified_delivered_wh": delivered,
        "verified_delivered_kwh": format_kwh(delivered),
        "verified_value_cents": value,
        "has_metering_concern": bool(faulty or unverified),
        "by_network": by_network,
    }


def supply_report(store: Store, *, network_code: str | None = None) -> Payload:
    """Source mix, storage, peak shaves and seasonal-plan servability."""
    if network_code is not None:
        dh.network_row(store, network_code)
    sources = dh_supply.list_sources(store, network_code=network_code)
    active = [s for s in sources if s["status"] == "active"]
    by_kind = entity.grouped_rows(
        active,
        "kind",
        lambda group: {
            "sources": len(group),
            "capacity_w": entity.total_of(group, "capacity_w"),
        },
    )
    total_capacity = entity.total_of(active, "capacity_w")
    for row in by_kind:
        row["share_bp"] = ratio_bp(int(row["capacity_w"]), total_capacity)
    tanks = dh_supply.list_tanks(store, network_code=network_code)
    peaks = dh_supply.list_peaks(store, network_code=network_code)
    executed = [p for p in peaks if p["status"] == "executed"]
    plans = dh_ops.list_plans(store, network_code=network_code)
    unservable = [
        str(p["code"]) for p in plans if p["status"] in ("draft", "approved") and not p["servable"]
    ]
    waste = entity.total_of([s for s in active if s["kind"] == "waste_heat"], "capacity_w")
    below_design = [str(s["code"]) for s in active if not s["meets_design_supply"]]
    return {
        "network": validate.optional_code(network_code, "network"),
        "source_count": len(sources),
        "active_source_count": len(active),
        "active_capacity_w": total_capacity,
        "waste_heat_w": waste,
        "waste_heat_share_bp": ratio_bp(waste, total_capacity),
        "below_design_supply_sources": below_design,
        "tank_count": len(tanks),
        "storage_capacity_wh": entity.total_of(tanks, "capacity_wh"),
        "stored_wh": entity.total_of(tanks, "stored_wh"),
        "storage_fill_bp": ratio_bp(
            entity.total_of(tanks, "stored_wh"), entity.total_of(tanks, "capacity_wh")
        ),
        "open_peak_shaves": len([p for p in peaks if p["status"] in ("planned", "approved")]),
        "executed_peak_shaves": len(executed),
        "peak_shaved_wh": entity.total_of(executed, "actual_wh"),
        "unservable_plans": unservable,
        "has_supply_concern": bool(unservable),
        "by_kind": by_kind,
    }
