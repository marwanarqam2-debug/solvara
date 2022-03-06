"""Battery dispatch plans and state-of-charge tracking.

A dispatch plan is a scheduled charge or discharge window for one
battery asset at a fixed power. The plan stores the operator-reported
initial state of charge (basis points), the exact grid-side energy for
the window, the stored-energy change after round-trip efficiency, and
the projected final state of charge. Completing a plan records the
measured final state of charge; the variance against projection is
reported, never hidden.

Arithmetic is integer-exact where the inputs allow it: a window whose
energy is not a whole number of watt-hours is refused. Efficiency and
state-of-charge projections are estimates by nature, so those two
divisions round half-up to the nearest watt-hour / basis point and the
rounding is documented here rather than applied silently elsewhere.

State of charge must be continuous across plans for one battery: a new
plan's initial charge must match the previous plan's projected (or, if
completed, measured) final charge, unless the operator explicitly
records a state-of-charge reset with a note (for example after a
battery-management-system recalibration).
"""

from __future__ import annotations

from solvara.assets import get_asset_row
from solvara.entity import Spec, present, present_all, require_row, require_unique_code
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_instant, period_seconds, require_period
from solvara.units import format_bp, format_kw, format_kwh, half_up_div, require_positive
from solvara.validate import optional_text, require_choice, require_code

DIRECTIONS = ("charge", "discharge")
PLAN_STATUSES = ("scheduled", "completed", "cancelled")
_DISPATCHABLE = ("operating", "curtailed")


def _require_bp(value: int, field: str) -> int:
    if not 0 <= value <= 10_000:
        raise ValidationError(f"{field} must be between 0% and 100%", code="soc_out_of_range")
    return value


def projection(
    *,
    direction: str,
    power_w: int,
    seconds: int,
    efficiency_bp: int,
    capacity_wh: int,
    initial_soc_bp: int,
) -> tuple[int, int, int]:
    """Return (grid energy Wh, stored-energy change Wh, projected SoC bp)."""
    watt_seconds = power_w * seconds
    if watt_seconds % 3600 != 0:
        raise ValidationError(
            "dispatch window energy is not a whole number of watt-hours;"
            " adjust power or window length",
            code="fractional_unit",
        )
    energy_wh = watt_seconds // 3600
    if direction == "charge":
        stored_wh = half_up_div(energy_wh * efficiency_bp, 10_000)
    else:
        stored_wh = -half_up_div(energy_wh * 10_000, efficiency_bp)
    delta_bp = half_up_div(stored_wh * 10_000, capacity_wh)
    return energy_wh, stored_wh, initial_soc_bp + delta_bp


_SPEC: Spec = (
    ("code", "code"),
    ("asset", "asset_code"),
    ("direction", "direction"),
    ("status", "status"),
    ("starts_at", "starts_at"),
    ("ends_at", "ends_at"),
    ("power_w", "power_w"),
    ("power_kw", lambda r: format_kw(int(r["power_w"]))),
    ("efficiency_bp", "efficiency_bp"),
    ("efficiency", lambda r: format_bp(int(r["efficiency_bp"]))),
    ("initial_soc_bp", "initial_soc_bp"),
    ("initial_soc", lambda r: format_bp(int(r["initial_soc_bp"]))),
    ("projected_soc_bp", "projected_soc_bp"),
    ("projected_soc", lambda r: format_bp(int(r["projected_soc_bp"]))),
    ("energy_wh", "energy_wh"),
    ("energy_kwh", lambda r: format_kwh(int(r["energy_wh"]))),
    ("stored_wh", "stored_wh"),
    ("final_soc_bp", "final_soc_bp"),
    (
        "final_soc",
        lambda r: format_bp(int(r["final_soc_bp"])) if r["final_soc_bp"] is not None else None,
    ),
    (
        "variance_bp",
        lambda r: (
            int(r["final_soc_bp"]) - int(r["projected_soc_bp"])
            if r["final_soc_bp"] is not None
            else None
        ),
    ),
    ("completed_at", "completed_at"),
    ("completed_by", "completed_by"),
    ("note", "note"),
)

_SELECT = (
    "SELECT dispatch_plans.*, assets.code AS asset_code FROM dispatch_plans"
    " JOIN assets ON assets.id = dispatch_plans.asset_id"
)


def _plan_row(store: Store, code: str) -> Row:
    row = store.fetch_one(f"{_SELECT} WHERE dispatch_plans.code = ?", (require_code(code),))
    return require_row(row, "dispatch plan", code, "dispatch_plan_not_found")


def _expected_soc_before(store: Store, asset_id: int, starts_at: str) -> int | None:
    """SoC the previous non-cancelled plan leaves the battery at, if any."""
    row = store.fetch_one(
        "SELECT status, projected_soc_bp, final_soc_bp FROM dispatch_plans"
        " WHERE asset_id = ? AND status != 'cancelled' AND ends_at <= ?"
        " ORDER BY ends_at DESC, id DESC LIMIT 1",
        (asset_id, starts_at),
    )
    if row is None:
        return None
    if row["status"] == "completed" and row["final_soc_bp"] is not None:
        return int(row["final_soc_bp"])
    return int(row["projected_soc_bp"])


def add_plan(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    direction: str,
    starts_at: str,
    ends_at: str,
    power_w: int,
    initial_soc_bp: int,
    efficiency_bp: int = 10_000,
    min_soc_bp: int = 0,
    max_soc_bp: int = 10_000,
    soc_reset: bool = False,
    note: str = "",
) -> Payload:
    code = require_code(code)
    direction = require_choice(direction, DIRECTIONS, "direction")
    start = parse_instant(starts_at, "starts_at")
    end = parse_instant(ends_at, "ends_at")
    require_period(start, end, "dispatch window")
    require_positive(power_w, "power")
    _require_bp(initial_soc_bp, "initial_soc")
    _require_bp(min_soc_bp, "min_soc")
    _require_bp(max_soc_bp, "max_soc")
    if min_soc_bp > max_soc_bp:
        raise ValidationError("min_soc must not exceed max_soc", code="soc_out_of_range")
    if not 0 < efficiency_bp <= 10_000:
        raise ValidationError(
            "efficiency must be above 0% and at most 100%", code="efficiency_out_of_range"
        )
    note = optional_text(note, "note")
    if soc_reset and not note:
        raise ValidationError(
            "a state-of-charge reset requires a note explaining it", code="note_required"
        )
    start_stamp, end_stamp = format_instant(start), format_instant(end)
    now = format_instant(now_utc())
    with store.transaction():
        asset = get_asset_row(store, asset_code)
        if asset["kind"] != "battery":
            raise ConflictError(
                f"dispatch plans require a battery asset, not {asset['kind']}",
                code="asset_kind_mismatch",
            )
        if asset["status"] not in _DISPATCHABLE:
            raise ConflictError(
                f"battery {asset_code} is {asset['status']} and cannot be dispatched",
                code="asset_not_dispatchable",
            )
        if power_w > int(asset["rated_power_w"]):
            raise ConflictError(
                f"dispatch power {power_w}W exceeds battery rating" f" {asset['rated_power_w']}W",
                code="power_above_rated",
            )
        require_unique_code(store, "dispatch_plans", code, "dispatch plan")
        overlap = store.fetch_one(
            "SELECT code FROM dispatch_plans WHERE asset_id = ?"
            " AND status != 'cancelled' AND starts_at < ? AND ? < ends_at LIMIT 1",
            (asset["id"], end_stamp, start_stamp),
        )
        if overlap is not None:
            raise ConflictError(
                f"dispatch window overlaps plan {overlap['code']} for {asset_code}",
                code="dispatch_overlap",
            )
        expected = _expected_soc_before(store, int(asset["id"]), start_stamp)
        if expected is not None and expected != initial_soc_bp and not soc_reset:
            raise ConflictError(
                f"initial state of charge {format_bp(initial_soc_bp)} does not match"
                f" the {format_bp(expected)} left by the previous plan; record a"
                " state-of-charge reset with a note if the battery was recalibrated",
                code="soc_discontinuity",
            )
        energy_wh, stored_wh, projected = projection(
            direction=direction,
            power_w=power_w,
            seconds=period_seconds(start, end),
            efficiency_bp=efficiency_bp,
            capacity_wh=int(asset["capacity_wh"]),
            initial_soc_bp=initial_soc_bp,
        )
        if not min_soc_bp <= projected <= max_soc_bp:
            raise ConflictError(
                f"projected state of charge {format_bp(projected)} leaves the allowed"
                f" band {format_bp(min_soc_bp)} to {format_bp(max_soc_bp)}",
                code="soc_out_of_range",
            )
        store.execute(
            "INSERT INTO dispatch_plans(code, asset_id, direction, status, starts_at,"
            " ends_at, power_w, efficiency_bp, initial_soc_bp, projected_soc_bp,"
            " energy_wh, stored_wh, note, created_at, updated_at)"
            " VALUES (?, ?, ?, 'scheduled', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                asset["id"],
                direction,
                start_stamp,
                end_stamp,
                power_w,
                efficiency_bp,
                initial_soc_bp,
                projected,
                energy_wh,
                stored_wh,
                note,
                now,
                now,
            ),
        )
        store.audit(
            actor,
            "battery.plan",
            "dispatch_plan",
            code,
            f"{direction} {asset_code} {start_stamp}..{end_stamp}",
        )
        return present(_plan_row(store, code), _SPEC)


def complete_plan(store: Store, actor: str, code: str, *, final_soc_bp: int) -> Payload:
    _require_bp(final_soc_bp, "final_soc")
    with store.transaction():
        row = _plan_row(store, code)
        if row["status"] != "scheduled":
            raise ConflictError(
                f"dispatch plan {code} is {row['status']} and cannot be completed",
                code="already_in_status",
            )
        now = format_instant(now_utc())
        store.execute(
            "UPDATE dispatch_plans SET status = 'completed', final_soc_bp = ?,"
            " completed_at = ?, completed_by = ?, updated_at = ? WHERE id = ?",
            (final_soc_bp, now, actor, now, row["id"]),
        )
        variance = final_soc_bp - int(row["projected_soc_bp"])
        store.audit(
            actor,
            "battery.complete",
            "dispatch_plan",
            str(row["code"]),
            f"final_soc_bp={final_soc_bp} variance_bp={variance}",
        )
        return present(_plan_row(store, code), _SPEC)


def cancel_plan(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = _plan_row(store, code)
        if row["status"] != "scheduled":
            raise ConflictError(
                f"dispatch plan {code} is {row['status']} and cannot be cancelled",
                code="already_in_status",
            )
        store.execute(
            "UPDATE dispatch_plans SET status = 'cancelled', updated_at = ? WHERE id = ?",
            (format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "battery.cancel", "dispatch_plan", str(row["code"]))
        return present(_plan_row(store, code), _SPEC)


def get_plan(store: Store, code: str) -> Payload:
    return present(_plan_row(store, code), _SPEC)


def list_plans(
    store: Store,
    *,
    asset_code: str | None = None,
    status: str | None = None,
    direction: str | None = None,
) -> list[Payload]:
    asset_code = require_code(asset_code) if asset_code is not None else None
    status = require_choice(status, PLAN_STATUSES, "status") if status is not None else None
    direction = (
        require_choice(direction, DIRECTIONS, "direction") if direction is not None else None
    )
    rows = store.fetch_all(
        _SELECT + " WHERE (? IS NULL OR assets.code = ?)"
        " AND (? IS NULL OR dispatch_plans.status = ?)"
        " AND (? IS NULL OR dispatch_plans.direction = ?)"
        " ORDER BY dispatch_plans.starts_at, dispatch_plans.code",
        (asset_code, asset_code, status, status, direction, direction),
    )
    return present_all(rows, _SPEC)


def soc_report(store: Store, asset_code: str) -> Payload:
    """Current known SoC plus scheduled movement and lifetime throughput.

    ``known`` is false until a plan completes: before that, the tool
    has only operator projections and says so instead of guessing.
    """
    asset = get_asset_row(store, asset_code)
    if asset["kind"] != "battery":
        raise ConflictError(
            f"state of charge applies to batteries, not {asset['kind']}",
            code="asset_kind_mismatch",
        )
    totals = store.fetch_one(
        "SELECT"
        " SUM(CASE WHEN status = 'completed' AND direction = 'charge'"
        "          THEN stored_wh ELSE 0 END) AS charged_wh,"
        " SUM(CASE WHEN status = 'completed' AND direction = 'discharge'"
        "          THEN -stored_wh ELSE 0 END) AS discharged_wh,"
        " SUM(CASE WHEN status = 'scheduled' THEN stored_wh ELSE 0 END)"
        "          AS scheduled_stored_wh,"
        " SUM(CASE WHEN status = 'scheduled' THEN 1 ELSE 0 END) AS scheduled_plans,"
        " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed_plans"
        " FROM dispatch_plans WHERE asset_id = ?",
        (asset["id"],),
    )
    latest = store.fetch_one(
        "SELECT code, final_soc_bp, ends_at FROM dispatch_plans"
        " WHERE asset_id = ? AND status = 'completed'"
        " ORDER BY ends_at DESC, id DESC LIMIT 1",
        (asset["id"],),
    )
    capacity_wh = int(asset["capacity_wh"])
    discharged_wh = int(totals["discharged_wh"] or 0) if totals else 0
    return {
        "asset": asset["code"],
        "site": asset["site_code"],
        "status": asset["status"],
        "capacity_wh": capacity_wh,
        "capacity_kwh": format_kwh(capacity_wh),
        "known": latest is not None,
        "soc_bp": int(latest["final_soc_bp"]) if latest else None,
        "soc": format_bp(int(latest["final_soc_bp"])) if latest else None,
        "last_completed_plan": latest["code"] if latest else None,
        "last_completed_ends_at": latest["ends_at"] if latest else None,
        "scheduled_plans": int(totals["scheduled_plans"] or 0) if totals else 0,
        "scheduled_stored_wh": int(totals["scheduled_stored_wh"] or 0) if totals else 0,
        "completed_plans": int(totals["completed_plans"] or 0) if totals else 0,
        "charged_wh": int(totals["charged_wh"] or 0) if totals else 0,
        "discharged_wh": discharged_wh,
        # One equivalent full cycle discharges the nameplate capacity.
        "equivalent_cycles_bp": half_up_div(discharged_wh * 10_000, capacity_wh),
    }
