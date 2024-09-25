"""Read-only battery fleet health report.

No measured capacity or state-of-health (SoH) is stored: a battery
asset carries only nameplate ``capacity_wh``, and a dispatch plan
the operator-reported initial SoC, the stored-energy change implied
by its efficiency assumption, and, once completed, the measured
final SoC.  SoH is therefore *estimated*, never presented as
measured: per completed plan, implied capacity is
``|stored Wh| / |final - initial SoC|`` and implied SoH that over
nameplate.  A faded battery swings further for the same stored
energy, so the estimate falls below 100%; it inherits the plan's
efficiency assumption and SoC reporting error, stated in the rules
rather than hidden.  Only plans ending on or before the as-of day
count, and only with a SoC swing of at least ``MIN_SOC_SWING_BP``
in the stored-energy direction -- a tiny or wrong-signed swing is
rounding noise, counted unusable, never averaged in.  The headline
is the median of usable per-plan estimates, unclamped (above 100%
is flagged, not trimmed).  No usable plan means unknown SoH:
counted and chased, not failed, since nothing proves it below the
floor.  Exit 1 is reserved for a known estimate below
``--min-soh-bp`` (exactly at the floor passes); idle (dispatchable,
no completed dispatch within ``--idle-days``, exactly at the
allowance passes) and deep-discharge (completed discharge ending
at or below ``--deep-discharge-bp``) flags warn at 0.  Equivalent
cycles follow ``battery soc``: discharged stored Wh over nameplate.
Status is the current snapshot; three batched queries feed it all.
"""

from __future__ import annotations

from datetime import date

from solvara.render import Payload
from solvara.store import Row
from solvara.timeutil import parse_day, parse_instant
from solvara.units import (
    format_bp,
    format_kw,
    format_kwh,
    half_up_div,
    mean_int,
    median_int,
    ratio_bp,
)

DEFAULT_MIN_SOH_BP, DEFAULT_IDLE_DAYS, DEFAULT_DEEP_DISCHARGE_BP = 8000, 90, 1000
MIN_SOC_SWING_BP = 500
DISPATCHABLE = ("operating", "curtailed")
# (band, low SoH bp inclusive, high exclusive or None); unknown first.
SOH_BANDS = (
    ("under_80pct", 0, 8000),
    ("80_to_90pct", 8000, 9000),
    ("90_to_100pct", 9000, 10001),
    ("over_100pct", 10001, None),
)
BAND_ORDER = ("unknown", *(name for name, _lo, _hi in SOH_BANDS))


def _band(soh_bp: int | None) -> str:
    if soh_bp is None:
        return "unknown"
    return next(n for n, lo, hi in SOH_BANDS if lo <= soh_bp and (hi is None or soh_bp < hi))


def _estimate(row: Row, nameplate_wh: int) -> tuple[int, int] | None:
    """(implied SoH bp, implied capacity Wh) for one completed plan.

    None when the swing is too small to read or moves against the
    stored energy: the plan then says nothing honest about capacity.
    """
    if row["final_soc_bp"] is None:
        return None
    swing = int(row["final_soc_bp"]) - int(row["initial_soc_bp"])
    stored = int(row["stored_wh"])
    if abs(swing) < MIN_SOC_SWING_BP or swing * stored <= 0:
        return None
    return (
        half_up_div(abs(stored) * 100_000_000, abs(swing) * nameplate_wh),
        half_up_div(abs(stored) * 10_000, abs(swing)),
    )


def battery_item(
    row: Row, plans: list[Row], day: date, min_soh: int, idle_days: int, deep_bp: int
) -> Payload:
    nameplate = int(row["capacity_wh"])
    completed: list[Row] = []
    after = scheduled = cancelled = 0
    for plan in plans:
        if plan["status"] == "scheduled":
            scheduled += 1
        elif plan["status"] == "cancelled":
            cancelled += 1
        elif parse_instant(str(plan["ends_at"])).date() <= day:
            completed.append(plan)
        else:
            after += 1
    estimates = [
        (str(p["ends_at"]), int(p["id"]), str(p["code"]), est)
        for p in completed
        if (est := _estimate(p, nameplate)) is not None
    ]
    sohs = [est[0] for _e, _i, _c, est in estimates]
    soh_bp = median_int(sohs)
    latest_est = max(estimates, default=None)
    last = max(completed, key=lambda p: (str(p["ends_at"]), int(p["id"])), default=None)
    days_idle = (day - parse_instant(str(last["ends_at"])).date()).days if last else None
    dispatchable = str(row["status"]) in DISPATCHABLE
    never = dispatchable and last is None
    idle = dispatchable and days_idle is not None and days_idle > idle_days
    deep = [
        p
        for p in completed
        if p["direction"] == "discharge"
        and p["final_soc_bp"] is not None
        and int(p["final_soc_bp"]) <= deep_bp
    ]
    observed = [int(p["initial_soc_bp"]) for p in completed] + [
        int(p["final_soc_bp"]) for p in completed if p["final_soc_bp"] is not None
    ]
    charged = sum(int(p["stored_wh"]) for p in completed if p["direction"] == "charge")
    discharged = sum(-int(p["stored_wh"]) for p in completed if p["direction"] == "discharge")
    installed = parse_day(str(row["installed_on"])) if row["installed_on"] else None
    age_days = (day - installed).days if installed else None
    below = soh_bp is not None and soh_bp < min_soh
    flags = [
        name
        for name, hit in (
            ("below_min_soh", below),
            ("unknown_soh", soh_bp is None),
            ("soh_above_nameplate", soh_bp is not None and soh_bp > 10_000),
            ("idle", idle),
            ("never_dispatched", never),
            ("deep_discharge", bool(deep)),
            ("unknown_install_date", installed is None),
            ("future_install_date", age_days is not None and age_days < 0),
        )
        if hit
    ]
    return {
        "asset": row["code"],
        "site": row["site_code"],
        "status": row["status"],
        "installed_on": row["installed_on"],
        "age_days": age_days,
        "rated_power_w": int(row["rated_power_w"]),
        "rated_kw": format_kw(int(row["rated_power_w"])),
        "nameplate_wh": nameplate,
        "nameplate_kwh": format_kwh(nameplate),
        "soh_bp": soh_bp,
        "soh": format_bp(soh_bp),
        "soh_band": _band(soh_bp),
        "below_min_soh": below,
        "soh_samples": len(sohs),
        "unusable_plans": len(completed) - len(sohs),
        "soh_min_bp": min(sohs, default=None),
        "soh_max_bp": max(sohs, default=None),
        "soh_mean_bp": mean_int(sohs),
        "latest_soh_bp": latest_est[3][0] if latest_est else None,
        "latest_soh_plan": latest_est[2] if latest_est else None,
        "implied_capacity_wh": median_int([est[1] for _e, _i, _c, est in estimates]),
        "completed_plans": len(completed),
        "charge_plans": sum(1 for p in completed if p["direction"] == "charge"),
        "discharge_plans": sum(1 for p in completed if p["direction"] == "discharge"),
        "completed_after_as_of": after,
        "scheduled_plans": scheduled,
        "cancelled_plans": cancelled,
        "charged_wh": charged,
        "discharged_wh": discharged,
        "equivalent_cycles_bp": ratio_bp(discharged, nameplate),
        "soc_known": last is not None and last["final_soc_bp"] is not None,
        "soc_bp": int(last["final_soc_bp"]) if last and last["final_soc_bp"] is not None else None,
        "min_observed_soc_bp": min(observed, default=None),
        "max_observed_soc_bp": max(observed, default=None),
        "mean_variance_bp": mean_int(
            [
                int(p["final_soc_bp"]) - int(p["projected_soc_bp"])
                for p in completed
                if p["final_soc_bp"] is not None
            ]
        ),
        "last_dispatch_ends_at": last["ends_at"] if last else None,
        "days_since_last_dispatch": days_idle,
        "idle": idle,
        "never_dispatched": never,
        "deep_discharge_events": len(deep),
        "deepest_soc_bp": min((int(p["final_soc_bp"]) for p in deep), default=None),
        "last_deep_discharge_plan": (
            max(deep, key=lambda p: (str(p["ends_at"]), int(p["id"])))["code"] if deep else None
        ),
        "flags": flags,
    }


def summarise(items: list[Payload]) -> Payload:
    sohs = [int(i["soh_bp"]) for i in items if i["soh_bp"] is not None]
    nameplate = sum(int(i["nameplate_wh"]) for i in items)
    discharged = sum(int(i["discharged_wh"]) for i in items)
    return {
        "batteries": len(items),
        "nameplate_wh": nameplate,
        "nameplate_kwh": format_kwh(nameplate),
        "rated_power_w": sum(int(i["rated_power_w"]) for i in items),
        "rated_kw": format_kw(sum(int(i["rated_power_w"]) for i in items)),
        "known_soh": len(sohs),
        "unknown_soh": len(items) - len(sohs),
        "below_min_soh": sum(1 for i in items if i["below_min_soh"]),
        "idle": sum(1 for i in items if i["idle"]),
        "never_dispatched": sum(1 for i in items if i["never_dispatched"]),
        "deep_discharge_batteries": sum(1 for i in items if i["deep_discharge_events"]),
        "deep_discharge_events": sum(int(i["deep_discharge_events"]) for i in items),
        "mean_soh_bp": mean_int(sohs),
        "median_soh_bp": median_int(sohs),
        "min_soh_bp": min(sohs, default=None),
        "max_soh_bp": max(sohs, default=None),
        "charged_wh": sum(int(i["charged_wh"]) for i in items),
        "discharged_wh": discharged,
        "equivalent_cycles_bp": ratio_bp(discharged, nameplate),
        "completed_plans": sum(int(i["completed_plans"]) for i in items),
        "soh_samples": sum(int(i["soh_samples"]) for i in items),
    }


def pick(rows: list[Payload], keys: str) -> list[Payload]:
    return [{key: row[key] for key in keys.split()} for row in rows]
