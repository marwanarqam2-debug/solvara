"""Battery arbitrage rollups: battery, site, direction and fleet sums.

Realised figures cover completed plans only and are plain sums of
the per-plan cents ``solvara.battery_arbitrage`` priced, so every
slice reconciles with the plans under it.  Scheduled plans roll
into separate pipeline fields and never enter the realised net or
the negative-net gate; cancelled plans are counted, not priced.
Equivalent full cycles discharge the nameplate capacity, as in
``battery soc``, and net cents per cycle spreads the window net
over those cycles.  A slice with unpriced completed energy has an
unknown net: the priced net is reported, named as priced, and only
a fully priced negative net is ``negative_net``.
"""

from __future__ import annotations

from solvara.render import Payload
from solvara.store import Row
from solvara.units import (
    format_bp,
    format_cents,
    format_kw,
    format_kwh,
    format_price_micro,
    half_up_div,
    mean_int,
    median_int,
    ratio_bp,
)


def _sum(plans: list[Payload], key: str) -> int:
    return sum(int(p[key]) for p in plans if p[key] is not None)


def _direction(plans: list[Payload], direction: str) -> list[Payload]:
    return [p for p in plans if p["direction"] == direction]


def summarise(plans: list[Payload], capacity_wh: int | None, *, gate: bool = True) -> Payload:
    """Aggregate one slice (battery, site, direction, or fleet).

    Realised figures cover completed plans only; scheduled plans
    roll into their own pipeline fields.  ``capacity_wh`` is the
    nameplate the equivalent-cycle figures divide by (one battery,
    or the summed nameplate of a site/fleet); ``None`` for a
    direction slice, where cycles are not a direction property and
    ``gate`` is off: a charge slice is negative by construction, so
    only battery/site/fleet slices carry the negative-net gate.
    """
    done = [p for p in plans if p["status"] == "completed"]
    scheduled = [p for p in plans if p["status"] == "scheduled"]
    cancelled = [p for p in plans if p["status"] == "cancelled"]
    charge, discharge = _direction(done, "charge"), _direction(done, "discharge")
    charge_wh, discharge_wh = _sum(charge, "energy_wh"), _sum(discharge, "energy_wh")
    stored_in = _sum(charge, "stored_wh")
    stored_out = -_sum(discharge, "stored_wh")
    cost = _sum(charge, "charge_cost_cents")
    revenue = _sum(discharge, "discharge_revenue_cents")
    net = revenue - cost
    unpriced_ws = _sum(done, "_unpriced_ws")
    charge_num, discharge_num = _sum(charge, "_numerator"), _sum(discharge, "_numerator")
    charge_priced_ws = _sum(charge, "_priced_ws")
    discharge_priced_ws = _sum(discharge, "_priced_ws")
    avg_charge = half_up_div(charge_num, charge_priced_ws) if charge_priced_ws else None
    avg_discharge = half_up_div(discharge_num, discharge_priced_ws) if discharge_priced_ws else None
    rte_bp = ratio_bp(discharge_wh, charge_wh) if charge_wh and discharge_wh else None
    cycles_bp = ratio_bp(stored_out, capacity_wh) if capacity_wh else None
    net_known = bool(done) and unpriced_ws == 0
    scheduled_cost = _sum(_direction(scheduled, "charge"), "charge_cost_cents")
    scheduled_revenue = _sum(_direction(scheduled, "discharge"), "discharge_revenue_cents")
    return {
        "plans": len(plans),
        "completed_plans": len(done),
        "scheduled_plans": len(scheduled),
        "cancelled_plans": len(cancelled),
        "completed_charge_plans": len(charge),
        "completed_discharge_plans": len(discharge),
        "charge_wh": charge_wh,
        "charge_kwh": format_kwh(charge_wh),
        "discharge_wh": discharge_wh,
        "discharge_kwh": format_kwh(discharge_wh),
        "stored_in_wh": stored_in,
        "stored_out_wh": stored_out,
        "net_stored_wh": stored_in - stored_out,
        "charge_cost_cents": cost,
        "charge_cost_usd": format_cents(cost),
        "discharge_revenue_cents": revenue,
        "discharge_revenue_usd": format_cents(revenue),
        "net_cents": net,
        "net_usd": format_cents(net),
        "margin_bp": ratio_bp(net, cost) if cost else None,
        "margin": format_bp(ratio_bp(net, cost) if cost else None),
        "revenue_cost_ratio_bp": ratio_bp(revenue, cost) if cost else None,
        "average_charge_price_micro_cents_per_kwh": avg_charge,
        "average_charge_price_usd_per_kwh": (
            format_price_micro(avg_charge) if avg_charge is not None else None
        ),
        "average_discharge_price_micro_cents_per_kwh": avg_discharge,
        "average_discharge_price_usd_per_kwh": (
            format_price_micro(avg_discharge) if avg_discharge is not None else None
        ),
        "price_spread_micro_cents_per_kwh": (
            avg_discharge - avg_charge
            if avg_charge is not None and avg_discharge is not None
            else None
        ),
        # Discharge price that would exactly cover the priced charge
        # cost over the priced discharge energy: numerator over
        # watt-seconds is micro-cents per kWh (see plan average).
        "breakeven_discharge_price_micro_cents_per_kwh": (
            half_up_div(charge_num, discharge_priced_ws) if discharge_priced_ws else None
        ),
        "round_trip_efficiency_bp": rte_bp,
        "round_trip_efficiency": format_bp(rte_bp),
        "charge_efficiency_bp": ratio_bp(stored_in, charge_wh) if charge_wh else None,
        "discharge_efficiency_bp": (ratio_bp(discharge_wh, stored_out) if stored_out else None),
        "weighted_plan_efficiency_bp": (
            half_up_div(
                sum(int(p["efficiency_bp"]) * int(p["energy_wh"]) for p in done),
                charge_wh + discharge_wh,
            )
            if charge_wh + discharge_wh
            else None
        ),
        "equivalent_cycles_bp": cycles_bp,
        "net_cents_per_cycle": (
            half_up_div(net * capacity_wh, stored_out) if capacity_wh and stored_out else None
        ),
        "net_milli_cents_per_discharge_kwh": (
            half_up_div(net * 1_000_000, discharge_wh) if discharge_wh else None
        ),
        "fully_priced_plans": sum(1 for p in done if p["fully_priced"]),
        "partially_priced_plans": sum(1 for p in done if p["partially_priced"]),
        "unpriced_plans": sum(1 for p in done if p["unpriced"]),
        "unpriced_charge_wh": half_up_div(_sum(charge, "_unpriced_ws"), 3600),
        "unpriced_discharge_wh": half_up_div(_sum(discharge, "_unpriced_ws"), 3600),
        "unpriced_wh": half_up_div(unpriced_ws, 3600),
        "completed_duration_seconds": _sum(done, "duration_seconds"),
        "mean_plan_net_cents": mean_int(
            [int(p["net_cents"]) for p in done if p["net_cents"] is not None]
        ),
        "median_plan_net_cents": median_int(
            [int(p["net_cents"]) for p in done if p["net_cents"] is not None]
        ),
        "scheduled_charge_wh": _sum(_direction(scheduled, "charge"), "energy_wh"),
        "scheduled_discharge_wh": _sum(_direction(scheduled, "discharge"), "energy_wh"),
        "scheduled_charge_cost_cents": scheduled_cost,
        "scheduled_discharge_revenue_cents": scheduled_revenue,
        "scheduled_net_cents": scheduled_revenue - scheduled_cost,
        "scheduled_unpriced_wh": half_up_div(_sum(scheduled, "_unpriced_ws"), 3600),
        "cancelled_energy_wh": _sum(cancelled, "energy_wh"),
        "assessed": bool(done),
        "net_known": net_known,
        "priced_net_negative": bool(done) and net < 0,
        "negative_net": gate and net_known and net < 0,
        "break_even": net_known and net == 0,
        "inventory_build": stored_in > stored_out,
        "inventory_draw": stored_out > stored_in,
        "attention_required": gate and net_known and net < 0,
    }


def battery_item(row: Row, plans: list[Payload]) -> Payload:
    summary = summarise(plans, int(row["capacity_wh"]))
    flags = [
        name
        for name, hit in (
            ("no_plans", not plans),
            ("no_completed_plans", not summary["completed_plans"]),
            ("no_charge_plans", bool(summary["completed_plans"]) and not summary["charge_wh"]),
            (
                "no_discharge_plans",
                bool(summary["completed_plans"]) and not summary["discharge_wh"],
            ),
            ("negative_net", bool(summary["negative_net"])),
            (
                "priced_net_negative_unpriced",
                bool(summary["priced_net_negative"]) and not summary["net_known"],
            ),
            ("break_even", bool(summary["break_even"])),
            ("unpriced_plans", bool(summary["unpriced_plans"])),
            ("partially_priced_plans", bool(summary["partially_priced_plans"])),
            ("inventory_build", bool(summary["inventory_build"])),
            ("inventory_draw", bool(summary["inventory_draw"])),
            ("scheduled_pipeline", bool(summary["scheduled_plans"])),
            ("cancelled_plans", bool(summary["cancelled_plans"])),
        )
        if hit
    ]
    return {
        "asset": row["code"],
        "site": row["site_code"],
        "status": row["status"],
        "capacity_wh": int(row["capacity_wh"]),
        "capacity_kwh": format_kwh(int(row["capacity_wh"])),
        "rated_power_w": int(row["rated_power_w"]),
        "rated_kw": format_kw(int(row["rated_power_w"])),
        **summary,
        "flags": flags,
        "plan_codes": [p["code"] for p in plans],
    }
