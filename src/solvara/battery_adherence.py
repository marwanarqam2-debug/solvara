"""Read-only battery dispatch-plan adherence: planned versus actual.

``battery health`` estimates state of health from SoC swings; this
report asks the operational question instead -- did each dispatch
plan land where it was scheduled to land?  A plan stores its planned
stored-energy change (``stored_wh``, signed, after the efficiency
assumption) and its projected final SoC; completing it records only
the measured final SoC.  Actual stored energy is therefore *inferred*
from the SoC endpoints over nameplate capacity,
``(final - initial) bp * capacity Wh / 10000`` half-up per plan, and
labelled inferred wherever it appears: it is not metered energy, and
it inherits SoC reporting error and any nameplate fade (which is
exactly what ``battery health`` estimates separately).  Variance in
watt-hours is actual minus planned, so Wh figures reconcile by
summation; variance in basis points is final minus projected SoC,
the endpoint miss.  The two differ by the projection's own rounding,
which is stated rather than smoothed over.

Headline adherence is energy-weighted over completed plans:
``10000 - sum|variance Wh| / sum|planned stored Wh|`` in bp, floored
at zero with the unclamped error ratio reported beside it, so one
large miss cannot hide behind many small exact plans (the on-target
rate, within ``--tolerance-bp`` of the projected endpoint, is the
count-based companion).  Completion is completed over due, where due
is completed plus still-scheduled plans starting in the window:
cancelled plans were withdrawn, so they are counted and rated
separately and never enter the completion denominator.  A scheduled
plan counts uncompleted whatever the window, so the report is
reproducible and is meant to be run over an elapsed period.  Exit 1
is reserved for a battery whose known adherence or completion is
below ``--min-adherence-bp`` (exactly at it passes); a battery with
no due plan is unknown, counted and chased, never failed.
"""

from __future__ import annotations

from solvara.render import Payload
from solvara.store import Row
from solvara.timeutil import parse_instant, period_seconds
from solvara.units import (
    format_bp,
    format_kw,
    format_kwh,
    half_up_div,
    mean_int,
    median_int,
    ratio_bp,
)

DEFAULT_MIN_ADHERENCE_BP = 9000
DEFAULT_TOLERANCE_BP = 200
DIRECTIONS = ("charge", "discharge")


def _classify(direction: str, variance_bp: int, tolerance_bp: int) -> str:
    """Direction-aware delivery class from the endpoint miss.

    Ending above projection over-delivers a charge but
    under-delivers a discharge; the sign alone does not say which.
    """
    if abs(variance_bp) <= tolerance_bp:
        return "on_target"
    over = variance_bp > 0 if direction == "charge" else variance_bp < 0
    return "over_delivered" if over else "under_delivered"


def plan_item(row: Row, tolerance_bp: int) -> Payload:
    """One plan in the window, planned against inferred actual."""
    capacity = int(row["capacity_wh"])
    planned = int(row["stored_wh"])
    completed = row["status"] == "completed" and row["final_soc_bp"] is not None
    final = int(row["final_soc_bp"]) if completed else None
    variance_bp = final - int(row["projected_soc_bp"]) if final is not None else None
    actual = (
        half_up_div((final - int(row["initial_soc_bp"])) * capacity, 10_000)
        if final is not None
        else None
    )
    variance_wh = actual - planned if actual is not None else None
    error_bp = (
        ratio_bp(abs(variance_wh), abs(planned)) if variance_wh is not None and planned else None
    )
    starts, ends = str(row["starts_at"]), str(row["ends_at"])
    return {
        "code": row["code"],
        "asset": row["asset_code"],
        "site": row["site_code"],
        "direction": row["direction"],
        "status": row["status"],
        "starts_at": starts,
        "ends_at": ends,
        "duration_seconds": period_seconds(parse_instant(starts), parse_instant(ends)),
        "power_w": int(row["power_w"]),
        "power_kw": format_kw(int(row["power_w"])),
        "efficiency_bp": int(row["efficiency_bp"]),
        "capacity_wh": capacity,
        "initial_soc_bp": int(row["initial_soc_bp"]),
        "projected_soc_bp": int(row["projected_soc_bp"]),
        "final_soc_bp": final,
        "variance_bp": variance_bp,
        "abs_variance_bp": abs(variance_bp) if variance_bp is not None else None,
        "planned_energy_wh": int(row["energy_wh"]),
        "planned_energy_kwh": format_kwh(int(row["energy_wh"])),
        "planned_stored_wh": planned,
        "actual_stored_wh": actual,
        "variance_wh": variance_wh,
        "abs_variance_wh": abs(variance_wh) if variance_wh is not None else None,
        "error_bp": error_bp,
        "adherence_bp": max(0, 10_000 - error_bp) if error_bp is not None else None,
        "classification": (
            _classify(str(row["direction"]), variance_bp, tolerance_bp)
            if variance_bp is not None
            else ("cancelled" if row["status"] == "cancelled" else "uncompleted")
        ),
        "on_target": abs(variance_bp) <= tolerance_bp if variance_bp is not None else None,
        "wrong_signed": bool(actual is not None and actual * planned < 0),
        "zero_actual": actual == 0,
        "completed_at": row["completed_at"],
        "completed_by": row["completed_by"],
    }


def _sum(plans: list[Payload], key: str) -> int:
    return sum(int(p[key]) for p in plans if p[key] is not None)


def summarise(plans: list[Payload], min_adherence_bp: int) -> Payload:
    """Aggregate one slice (battery, site, direction, or fleet)."""
    done = [p for p in plans if p["status"] == "completed"]
    scheduled = [p for p in plans if p["status"] == "scheduled"]
    cancelled = [p for p in plans if p["status"] == "cancelled"]
    due = len(done) + len(scheduled)
    planned_abs = sum(abs(int(p["planned_stored_wh"])) for p in done)
    gross = _sum(done, "abs_variance_wh")
    error_bp = ratio_bp(gross, planned_abs) if done and planned_abs else None
    adherence_bp = max(0, 10_000 - error_bp) if error_bp is not None else None
    completion_bp = ratio_bp(len(done), due)
    variances = [int(p["variance_bp"]) for p in done if p["variance_bp"] is not None]
    abs_variances = [abs(v) for v in variances]
    below_adherence = adherence_bp is not None and adherence_bp < min_adherence_bp
    below_completion = completion_bp is not None and completion_bp < min_adherence_bp
    by_class = {
        name: sum(1 for p in done if p["classification"] == name)
        for name in ("on_target", "under_delivered", "over_delivered")
    }
    return {
        "plans": len(plans),
        "due_plans": due,
        "completed_plans": len(done),
        "scheduled_plans": len(scheduled),
        "cancelled_plans": len(cancelled),
        "charge_plans": sum(1 for p in plans if p["direction"] == "charge"),
        "discharge_plans": sum(1 for p in plans if p["direction"] == "discharge"),
        "completed_charge_plans": sum(1 for p in done if p["direction"] == "charge"),
        "completed_discharge_plans": sum(1 for p in done if p["direction"] == "discharge"),
        "completion_rate_bp": completion_bp,
        "completion_rate": format_bp(completion_bp),
        "cancellation_rate_bp": ratio_bp(len(cancelled), len(plans)),
        "planned_stored_wh": _sum(done, "planned_stored_wh"),
        "planned_due_stored_wh": _sum(done + scheduled, "planned_stored_wh"),
        "planned_scheduled_stored_wh": _sum(scheduled, "planned_stored_wh"),
        "planned_cancelled_stored_wh": _sum(cancelled, "planned_stored_wh"),
        "actual_stored_wh": _sum(done, "actual_stored_wh"),
        "variance_wh": _sum(done, "variance_wh"),
        "abs_variance_wh": gross,
        "planned_abs_stored_wh": planned_abs,
        "actual_abs_stored_wh": sum(
            abs(int(p["actual_stored_wh"])) for p in done if p["actual_stored_wh"] is not None
        ),
        "planned_charge_stored_wh": _sum(
            [p for p in done if p["direction"] == "charge"], "planned_stored_wh"
        ),
        "actual_charge_stored_wh": _sum(
            [p for p in done if p["direction"] == "charge"], "actual_stored_wh"
        ),
        "planned_discharge_stored_wh": _sum(
            [p for p in done if p["direction"] == "discharge"], "planned_stored_wh"
        ),
        "actual_discharge_stored_wh": _sum(
            [p for p in done if p["direction"] == "discharge"], "actual_stored_wh"
        ),
        "planned_grid_energy_wh": _sum(done, "planned_energy_wh"),
        "planned_due_grid_energy_wh": _sum(done + scheduled, "planned_energy_wh"),
        "mean_initial_soc_bp": mean_int([int(p["initial_soc_bp"]) for p in done]),
        "mean_projected_soc_bp": mean_int([int(p["projected_soc_bp"]) for p in done]),
        "mean_final_soc_bp": mean_int(
            [int(p["final_soc_bp"]) for p in done if p["final_soc_bp"] is not None]
        ),
        "mean_variance_bp": mean_int(variances),
        "median_variance_bp": median_int(variances),
        "mean_abs_variance_bp": mean_int(abs_variances),
        "median_abs_variance_bp": median_int(abs_variances),
        "min_variance_bp": min(variances, default=None),
        "max_variance_bp": max(variances, default=None),
        "max_abs_variance_bp": max(abs_variances, default=None),
        "mean_plan_adherence_bp": mean_int(
            [int(p["adherence_bp"]) for p in done if p["adherence_bp"] is not None]
        ),
        "median_plan_adherence_bp": median_int(
            [int(p["adherence_bp"]) for p in done if p["adherence_bp"] is not None]
        ),
        **{f"{name}_plans": count for name, count in by_class.items()},
        "on_target_rate_bp": ratio_bp(by_class["on_target"], len(done)),
        "wrong_signed_plans": sum(1 for p in done if p["wrong_signed"]),
        "zero_actual_plans": sum(1 for p in done if p["zero_actual"]),
        "error_bp": error_bp,
        "adherence_bp": adherence_bp,
        "adherence": format_bp(adherence_bp),
        "assessed": due > 0,
        "below_min_adherence": below_adherence,
        "below_min_completion": below_completion,
        "attention_required": below_adherence or below_completion,
    }


def battery_item(row: Row, plans: list[Payload], min_adherence_bp: int) -> Payload:
    summary = summarise(plans, min_adherence_bp)
    flags = [
        name
        for name, hit in (
            ("no_plans", not plans),
            ("no_due_plans", summary["due_plans"] == 0),
            ("no_completed_plans", bool(summary["due_plans"]) and not summary["completed_plans"]),
            ("uncompleted_plans", bool(summary["scheduled_plans"])),
            ("cancelled_plans", bool(summary["cancelled_plans"])),
            ("off_target_plans", summary["completed_plans"] > summary["on_target_plans"]),
            ("wrong_signed_plans", bool(summary["wrong_signed_plans"])),
            ("zero_actual_plans", bool(summary["zero_actual_plans"])),
            ("below_min_adherence", bool(summary["below_min_adherence"])),
            ("below_min_completion", bool(summary["below_min_completion"])),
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


def pick(rows: list[Payload], keys: str) -> list[Payload]:
    return [{key: row[key] for key in keys.split()} for row in rows]
