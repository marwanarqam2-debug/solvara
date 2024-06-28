"""Dispatch signals: instructions sent to a VPP portfolio.

A signal asks an active portfolio for a named response (discharge,
charge, curtail, load shift, frequency response) over an exact
minute window on one day. The requested power, together with every
other open signal overlapping that window, may never exceed the
active enrolled capacity covering the day, so the aggregator
cannot be instructed beyond what it has contracted. Completion
records delivered power and energy second-person: delivered power
is bounded by the same active capacity, delivered energy by
delivered power over the window exactly, and over-delivery against
the request is reported as a performance ratio above 100%, never
clamped back to the request.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive
from solvara.vpp_enrollments import active_capacity_w
from solvara.vpp_portfolios import require_active_portfolio

SIGNAL_KINDS = (
    "discharge",
    "charge",
    "curtail",
    "load_increase",
    "load_decrease",
    "frequency_response",
)
SIGNAL_STATUSES = ("issued", "acknowledged", "completed", "failed", "cancelled")
SIGNAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "issued": ("acknowledged", "cancelled"),
    "acknowledged": ("completed", "failed", "cancelled"),
    "completed": (),
    "failed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT vpp_dispatch_signals.*, vpp_portfolios.code AS portfolio_code,"
    " vpp_portfolios.status AS portfolio_status"
    " FROM vpp_dispatch_signals"
    " JOIN vpp_portfolios"
    " ON vpp_portfolios.id = vpp_dispatch_signals.portfolio_id"
)
_SPEC: entity.Spec = (
    "code",
    ("portfolio", "portfolio_code"),
    "kind",
    "dispatch_on",
    "start_minute",
    "duration_minutes",
    "requested_power_w",
    entity.kw_field("requested_power_kw", "requested_power_w"),
    "delivered_power_w",
    entity.kw_field("delivered_power_kw", "delivered_power_w", optional=True),
    "delivered_energy_wh",
    entity.kwh_field("delivered_energy_kwh", "delivered_energy_wh", optional=True),
    "status",
    "created_by",
    "completed_by",
    "completed_on",
    *entity.SPEC_TAIL,
)
signal_row = entity.row_lookup(_SELECT, "vpp_dispatch_signals", "dispatch signal")


def window_bounds(start_minute: int, duration_minutes: int) -> None:
    """One minute window inside one day; shared with market bids."""
    if not 0 <= start_minute <= 1439:
        raise errors.ValidationError(
            "start_minute must be between 0 and 1439", code="start_minute_out_of_range"
        )
    if not 1 <= duration_minutes <= 1440:
        raise errors.ValidationError(
            "duration must be between 1 and 1440 minutes", code="duration_out_of_range"
        )
    if start_minute + duration_minutes > 1440:
        raise errors.ValidationError(
            f"window {start_minute}+{duration_minutes} minutes runs past midnight",
            code="window_past_midnight",
        )


def present_signal(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    requested = int(row["requested_power_w"])
    presented["end_minute"] = int(row["start_minute"]) + int(row["duration_minutes"])
    presented["requested_energy_wh"] = requested * int(row["duration_minutes"]) // 60
    capacity = active_capacity_w(store, row["portfolio_id"], str(row["dispatch_on"]))
    presented["active_capacity_w"] = capacity
    presented["requested_share_bp"] = ratio_bp(requested, capacity)
    if row["delivered_power_w"] is None:
        presented["performance_bp"] = None
        presented["shortfall_w"] = None
        presented["met_request"] = None
    else:
        delivered = int(row["delivered_power_w"])
        presented["performance_bp"] = ratio_bp(delivered, requested)
        presented["shortfall_w"] = max(0, requested - delivered)
        presented["met_request"] = delivered >= requested
    baseline = store.fetch_one(
        "SELECT code, baseline_power_w FROM vpp_baselines"
        " WHERE portfolio_id = ? AND status = 'verified'"
        " AND baseline_on <= ? ORDER BY baseline_on DESC, code DESC LIMIT 1",
        (row["portfolio_id"], row["dispatch_on"]),
    )
    if baseline is None:
        presented["baseline"] = None
        presented["baseline_power_w"] = None
        presented["response_vs_baseline_w"] = None
    else:
        presented["baseline"] = baseline["code"]
        presented["baseline_power_w"] = int(baseline["baseline_power_w"])
        presented["response_vs_baseline_w"] = (
            int(row["delivered_power_w"]) - int(baseline["baseline_power_w"])
            if row["delivered_power_w"] is not None
            else None
        )
    return presented


get_signal = entity.derived_presenter(signal_row, present_signal)
list_signals = entity.presenting_lister(
    "list_signals",
    _SELECT,
    _SPEC,
    "vpp_dispatch_signals.dispatch_on, vpp_dispatch_signals.start_minute,"
    " vpp_dispatch_signals.code",
    (
        ("portfolio_code", "vpp_portfolios.code", validate.optional_code),
        (
            "status",
            "vpp_dispatch_signals.status",
            validate.choice_filter(SIGNAL_STATUSES, "status"),
        ),
        ("kind", "vpp_dispatch_signals.kind", validate.choice_filter(SIGNAL_KINDS, "kind")),
    ),
    get_signal,
)


def add_signal(
    store: Store,
    actor: str,
    *,
    code: str,
    portfolio_code: str,
    kind: str,
    dispatch_on: str,
    start_minute: int,
    duration_minutes: int,
    requested_power_w: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, SIGNAL_KINDS, "kind")
    day = parse_day(dispatch_on, "dispatch_on").isoformat()
    window_bounds(start_minute, duration_minutes)
    require_positive(requested_power_w, "requested_power")
    note = validate.optional_text(note, "note")
    with store.transaction():
        portfolio = require_active_portfolio(store, portfolio_code)
        capacity = active_capacity_w(store, portfolio["id"], day)
        if requested_power_w > capacity:
            raise errors.ValidationError(
                f"requested_power {requested_power_w} W exceeds portfolio"
                f" {portfolio_code} active capacity {capacity} W on {day}",
                code="signal_exceeds_active_capacity",
            )
        overlapping = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(requested_power_w), 0) AS total"
                " FROM vpp_dispatch_signals WHERE portfolio_id = ?"
                " AND dispatch_on = ?"
                " AND status IN ('issued','acknowledged')"
                " AND start_minute < ? AND ? < start_minute + duration_minutes",
                (portfolio["id"], day, start_minute + duration_minutes, start_minute),
            )
        )
        total = int(overlapping["total"]) + requested_power_w
        if total > capacity:
            raise errors.ConflictError(
                f"open dispatch signals on portfolio {portfolio_code}"
                f" overlapping that window would total {total} W,"
                f" above its {capacity} W active capacity on {day}",
                code="signal_window_oversold",
            )
        return entity.create_row(
            store,
            actor,
            table="vpp_dispatch_signals",
            label="dispatch signal",
            values={
                "code": code,
                "portfolio_id": portfolio["id"],
                "kind": kind,
                "dispatch_on": day,
                "start_minute": start_minute,
                "duration_minutes": duration_minutes,
                "requested_power_w": requested_power_w,
                "status": "issued",
                "delivered_power_w": None,
                "delivered_energy_wh": None,
                "completed_by": None,
                "completed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="vppdispatch.add",
            entity="vpp_dispatch_signal",
            detail=f"{kind} {requested_power_w} W on {portfolio_code} {day}",
            present_row=lambda s, c: get_signal(s, c),
        )


def set_signal_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    delivered_power_w: int | None = None,
    delivered_energy_wh: int | None = None,
) -> Payload:
    target = validate.require_choice(status, SIGNAL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = signal_row(store, code)
        entity.check_transition(
            "dispatch signal", code, str(row["status"]), target, SIGNAL_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "completed":
            if delivered_power_w is None or delivered_energy_wh is None:
                raise errors.ValidationError(
                    "completing a dispatch signal needs delivered power and energy",
                    code="delivered_required",
                )
            require_non_negative(delivered_power_w, "delivered_power")
            require_non_negative(delivered_energy_wh, "delivered_energy")
            entity.second_person(
                row, "created_by", actor, "dispatch signal", code, "issued", "complete it"
            )
            if day < str(row["dispatch_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes dispatch_on {row['dispatch_on']}",
                    code="completed_before_dispatch",
                )
            capacity = active_capacity_w(store, row["portfolio_id"], str(row["dispatch_on"]))
            if delivered_power_w > capacity:
                raise errors.ValidationError(
                    f"delivered_power {delivered_power_w} W exceeds portfolio"
                    f" {row['portfolio_code']} active capacity {capacity} W"
                    f" on {row['dispatch_on']}",
                    code="delivered_exceeds_active_capacity",
                )
            if delivered_energy_wh * 60 > delivered_power_w * int(row["duration_minutes"]):
                raise errors.ValidationError(
                    f"delivered_energy {delivered_energy_wh} Wh exceeds"
                    f" {delivered_power_w} W over {row['duration_minutes']} minutes",
                    code="delivered_energy_exceeds_power",
                )
            extra = {
                "delivered_power_w": delivered_power_w,
                "delivered_energy_wh": delivered_energy_wh,
                "completed_by": actor,
                "completed_on": day,
            }
        elif delivered_power_w is not None or delivered_energy_wh is not None:
            raise errors.ValidationError(
                "delivered power and energy are recorded only on completion",
                code="delivered_not_applicable",
            )
        if target in ("acknowledged", "completed"):
            require_active_portfolio(store, str(row["portfolio_code"]))
        entity.apply_status_change(
            store,
            actor,
            table="vpp_dispatch_signals",
            label="dispatch signal",
            row=row,
            target=target,
            transitions=SIGNAL_TRANSITIONS,
            audit_action="vppdispatch.status",
            entity="vpp_dispatch_signal",
            extra=extra,
        )
        return get_signal(store, code)
