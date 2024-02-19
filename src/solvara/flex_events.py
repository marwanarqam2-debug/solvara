"""Flexibility events and their dispatch to enrolled loads.

An event calls a stated number of watts, in one direction, for a
stated window, under one active aggregator contract. Scheduling
refuses a target above the contract commitment or the portfolio's
active capacity in that direction, a window outside the contract
dates or longer than the portfolio accepts, and any overlap with
another live event for the same portfolio — the same load cannot
be promised to two events at once.

Dispatch is where the promise becomes instructions. It must happen
at least the portfolio's minimum notice before the event starts,
and allocation is greedy by ramp time (fastest first, code as
tiebreak) over loads that are active, match the direction, are
inside their availability window for the whole event, can sustain
the duration, can ramp within the notice given, and are not still
recovering from a previous event. If eligible capacity cannot
cover the target the whole dispatch rolls back: a partial
instruction set is never left behind. Each instruction is a coded
dispatch the load acknowledges, opts out of, or fails.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.flex_contracts import contract_row
from solvara.flexibility import DIRECTIONS, active_capacity_w
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_day, parse_instant
from solvara.units import format_kw, ratio_bp, require_positive

EVENT_STATUSES = ("scheduled", "dispatched", "completed", "measured", "settled", "cancelled")
EVENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("dispatched", "cancelled"),
    "dispatched": ("completed", "cancelled"),
    "completed": ("measured",),
    "measured": ("settled",),
    "settled": (),
    "cancelled": (),
}
_EVENT_SELECT = (
    "SELECT flex_events.*, flex_contracts.code AS contract_code,"
    " flex_contracts.committed_w AS committed_w,"
    " flex_contracts.starts_on AS contract_starts_on,"
    " flex_contracts.ends_on AS contract_ends_on,"
    " flex_contracts.status AS contract_status,"
    " flex_portfolios.id AS portfolio_id,"
    " flex_portfolios.code AS portfolio_code,"
    " flex_portfolios.status AS portfolio_status,"
    " flex_portfolios.baseline_days AS baseline_days,"
    " flex_portfolios.baseline_x_days AS baseline_x_days,"
    " flex_portfolios.adjustment_cap_bp AS adjustment_cap_bp,"
    " flex_portfolios.min_notice_minutes AS min_notice_minutes,"
    " flex_portfolios.max_event_minutes AS max_event_minutes,"
    " sites.code AS site_code FROM flex_events"
    " JOIN flex_contracts ON flex_contracts.id = flex_events.contract_id"
    " JOIN flex_portfolios ON flex_portfolios.id = flex_contracts.portfolio_id"
    " JOIN sites ON sites.id = flex_portfolios.site_id"
)
_EVENT_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    ("portfolio", "portfolio_code"),
    ("site", "site_code"),
    "direction",
    "starts_at",
    "ends_at",
    "target_w",
    entity.kw_field("target_kw", "target_w"),
    "baseline_method",
    "status",
    "created_by",
    "dispatched_by",
    "dispatched_at",
    *entity.SPEC_TAIL,
)
event_row = entity.row_lookup(_EVENT_SELECT, "flex_events", "flex event")


def duration_minutes(row: Row) -> int:
    start = parse_instant(str(row["starts_at"]))
    end = parse_instant(str(row["ends_at"]))
    return int((end - start).total_seconds()) // 60


def present_event(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _EVENT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM flex_dispatches WHERE event_id = ?)"
            "   AS dispatch_count,"
            " (SELECT COALESCE(SUM(instructed_w), 0) FROM flex_dispatches"
            "   WHERE event_id = ?) AS instructed_w,"
            " (SELECT COUNT(*) FROM flex_dispatches WHERE event_id = ?"
            "   AND status = 'acknowledged') AS acknowledged_count,"
            " (SELECT COUNT(*) FROM flex_dispatches WHERE event_id = ?"
            "   AND status = 'opted_out') AS opted_out_count,"
            " (SELECT COUNT(*) FROM flex_dispatches WHERE event_id = ?"
            "   AND status = 'failed') AS failed_count,"
            " (SELECT COALESCE(SUM(baseline_w), 0) FROM flex_baselines"
            "   WHERE event_id = ?) AS baseline_w,"
            " (SELECT COUNT(*) FROM flex_measurements WHERE event_id = ?)"
            "   AS measurement_count,"
            " (SELECT COALESCE(SUM(delivered_w), 0) FROM flex_measurements"
            "   WHERE event_id = ?) AS delivered_w,"
            " (SELECT COALESCE(SUM(delivered_wh), 0) FROM flex_measurements"
            "   WHERE event_id = ?) AS delivered_wh",
            (row["id"],) * 9,
        )
    )
    presented["duration_minutes"] = duration_minutes(row)
    for key in (
        "dispatch_count",
        "instructed_w",
        "acknowledged_count",
        "opted_out_count",
        "failed_count",
        "baseline_w",
        "measurement_count",
        "delivered_w",
        "delivered_wh",
    ):
        presented[key] = int(totals[key])
    presented["instructed_kw"] = format_kw(int(totals["instructed_w"]))
    presented["delivered_kw"] = format_kw(int(totals["delivered_w"]))
    presented["performance_bp"] = ratio_bp(int(totals["delivered_w"]), int(totals["instructed_w"]))
    return presented


get_event = entity.derived_presenter(event_row, present_event)
list_events = entity.presenting_lister(
    "list_events",
    _EVENT_SELECT,
    _EVENT_SPEC,
    "flex_events.starts_at, flex_events.code",
    (
        ("contract_code", "flex_contracts.code", validate.optional_code),
        ("portfolio_code", "flex_portfolios.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "flex_events.status", validate.choice_filter(EVENT_STATUSES, "status")),
        ("direction", "flex_events.direction", validate.choice_filter(DIRECTIONS, "direction")),
    ),
    get_event,
)


def whole_minutes(moment: datetime, field: str) -> datetime:
    if moment.second or moment.microsecond:
        raise ValidationError(
            f"{field} must be a whole minute: {format_instant(moment)}",
            code="not_whole_minute",
        )
    return moment


def add_event(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    direction: str,
    starts_at: str,
    ends_at: str,
    target_w: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    if len(code) > 28:
        raise ValidationError(
            "event code must be at most 28 chars so dispatch and baseline"
            " codes can carry their suffixes",
            code="event_code_too_long",
        )
    direction = validate.require_choice(direction, DIRECTIONS, "direction")
    start = whole_minutes(parse_instant(starts_at, "starts_at"), "starts_at")
    end = whole_minutes(parse_instant(ends_at, "ends_at"), "ends_at")
    if end <= start:
        raise ValidationError("ends_at must be after starts_at", code="bad_period")
    minutes = int((end - start).total_seconds()) // 60
    if minutes < 15:
        raise ValidationError("an event must last at least 15 minutes", code="event_too_short")
    require_positive(target_w, "target_kw")
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = contract_row(store, contract_code)
        if contract["status"] != "active":
            raise ConflictError(
                f"flex contract {contract_code} is {contract['status']}, not active",
                code="contract_not_active",
            )
        if contract["portfolio_status"] != "active":
            raise ConflictError(
                f"portfolio {contract['portfolio_code']} is"
                f" {contract['portfolio_status']}, not active",
                code="portfolio_not_active",
            )
        portfolio = store.fetch_one(
            "SELECT * FROM flex_portfolios WHERE id = ?", (contract["portfolio_id"],)
        )
        portfolio = entity.require_written(portfolio)
        if minutes > int(portfolio["max_event_minutes"]):
            raise ValidationError(
                f"event lasts {minutes} minutes; portfolio"
                f" {contract['portfolio_code']} accepts at most"
                f" {portfolio['max_event_minutes']}",
                code="event_too_long",
            )
        if target_w > int(contract["committed_w"]):
            raise ValidationError(
                f"target {format_kw(target_w)} kW exceeds the"
                f" {format_kw(int(contract['committed_w']))} kW committed"
                f" under contract {contract_code}",
                code="target_above_commitment",
            )
        capacity = active_capacity_w(store, contract["portfolio_id"], direction)
        if target_w > capacity:
            raise ConflictError(
                f"target {format_kw(target_w)} kW exceeds the"
                f" {format_kw(capacity)} kW of active {direction} capacity"
                f" in portfolio {contract['portfolio_code']}",
                code="target_above_capacity",
            )
        contract_start = parse_day(str(contract["starts_on"]))
        contract_end = parse_day(str(contract["ends_on"])) + timedelta(days=1)
        if start.date() < contract_start or end.date() > contract_end:
            raise ValidationError(
                f"event {format_instant(start)}..{format_instant(end)} lies"
                f" outside contract {contract_code} dates"
                f" {contract['starts_on']}..{contract['ends_on']} inclusive",
                code="event_outside_contract",
            )
        overlap = store.fetch_one(
            "SELECT flex_events.code AS code FROM flex_events"
            " JOIN flex_contracts ON flex_contracts.id = flex_events.contract_id"
            " WHERE flex_contracts.portfolio_id = ?"
            " AND flex_events.status IN ('scheduled','dispatched')"
            " AND flex_events.starts_at < ? AND ? < flex_events.ends_at"
            " ORDER BY flex_events.code LIMIT 1",
            (contract["portfolio_id"], format_instant(end), format_instant(start)),
        )
        if overlap is not None:
            raise ConflictError(
                f"event overlaps live event {overlap['code']} for portfolio"
                f" {contract['portfolio_code']}",
                code="event_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="flex_events",
            label="flex event",
            values={
                "code": code,
                "contract_id": contract["id"],
                "direction": direction,
                "starts_at": format_instant(start),
                "ends_at": format_instant(end),
                "target_w": target_w,
                "baseline_method": portfolio["baseline_method"],
                "status": "scheduled",
                "created_by": actor,
                "dispatched_by": None,
                "dispatched_at": None,
                "note": note,
            },
            audit_action="flexevent.add",
            entity="flex_event",
            detail=(
                f"{direction} {format_kw(target_w)} kW"
                f" {format_instant(start)}..{format_instant(end)}"
                f" under {contract_code}"
            ),
            present_row=lambda s, c: get_event(s, c),
        )


def _eligible_loads(store: Store, event: Row, dispatched_at: datetime) -> list[Row]:
    start = parse_instant(str(event["starts_at"]))
    end = parse_instant(str(event["ends_at"]))
    minutes = duration_minutes(event)
    start_minute = start.hour * 60 + start.minute
    loads = store.fetch_all(
        "SELECT * FROM flex_loads WHERE portfolio_id = ? AND status = 'active'"
        " AND direction = ? ORDER BY ramp_minutes, code",
        (event["portfolio_id"], event["direction"]),
    )
    eligible: list[Row] = []
    for load in loads:
        if int(load["max_duration_minutes"]) < minutes:
            continue
        if start_minute < int(load["window_start_minute"]):
            continue
        if start_minute + minutes > int(load["window_end_minute"]):
            continue
        if dispatched_at + timedelta(minutes=int(load["ramp_minutes"])) > start:
            continue
        busy = store.fetch_one(
            "SELECT flex_dispatches.code AS code FROM flex_dispatches"
            " JOIN flex_events ON flex_events.id = flex_dispatches.event_id"
            " WHERE flex_dispatches.load_id = ?"
            " AND flex_dispatches.status IN ('instructed','acknowledged')"
            " AND flex_events.status IN ('dispatched','completed','measured','settled')"
            " AND flex_events.id != ?"
            " AND flex_events.starts_at < ?"
            # strftime, not datetime(): stored instants use a T
            # separator and Z suffix; a space-separated rendering
            # compares below every stored instant and would
            # silently disable this recovery check.
            " AND strftime('%Y-%m-%dT%H:%M:%SZ', flex_events.ends_at,"
            " '+' || ? || ' minutes') > ?"
            " ORDER BY flex_dispatches.code LIMIT 1",
            (
                load["id"],
                event["id"],
                format_instant(end),
                int(load["recovery_minutes"]),
                format_instant(start),
            ),
        )
        if busy is not None:
            continue
        eligible.append(load)
    return eligible


def _dispatch_event(store: Store, actor: str, event: Row, at: str | None) -> None:
    if not at:
        raise ValidationError(
            "dispatching an event requires --at (the dispatch instant)",
            code="dispatch_time_required",
        )
    dispatched_at = whole_minutes(parse_instant(at, "at"), "at")
    start = parse_instant(str(event["starts_at"]))
    notice = int(event["min_notice_minutes"])
    if dispatched_at > start - timedelta(minutes=notice):
        raise ConflictError(
            f"dispatch at {format_instant(dispatched_at)} gives less than"
            f" the {notice} minutes' notice portfolio"
            f" {event['portfolio_code']} requires before"
            f" {format_instant(start)}",
            code="insufficient_notice",
        )
    loads = _eligible_loads(store, event, dispatched_at)
    capacity = sum(int(load["enrolled_w"]) for load in loads)
    target = int(event["target_w"])
    if capacity < target:
        raise ConflictError(
            f"only {format_kw(capacity)} kW of eligible {event['direction']}"
            f" capacity can serve event {event['code']};"
            f" target is {format_kw(target)} kW",
            code="insufficient_flexible_capacity",
        )
    remaining = target
    for index, load in enumerate(loads, start=1):
        if remaining <= 0:
            break
        instructed = min(int(load["enrolled_w"]), remaining)
        remaining -= instructed
        entity.insert_coded_row(
            store,
            actor,
            table="flex_dispatches",
            values={
                "code": f"{event['code']}-D{index:02d}",
                "event_id": event["id"],
                "load_id": load["id"],
                "instructed_w": instructed,
                "status": "instructed",
                "acknowledged_at": None,
                "created_by": actor,
                "note": "",
            },
            audit_action="flexdispatch.add",
            entity="flex_dispatch",
            detail=(
                f"{load['code']} instructed {format_kw(instructed)} kW"
                f" for event {event['code']}"
            ),
        )


def set_event_status(
    store: Store, actor: str, code: str, status: str, at: str | None = None
) -> Payload:
    target = validate.require_choice(status, EVENT_STATUSES, "status")
    with store.transaction():
        event = event_row(store, code)
        entity.check_transition("flex event", code, str(event["status"]), target, EVENT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "dispatched":
            _dispatch_event(store, actor, event, at)
            extra = {
                "dispatched_by": actor,
                "dispatched_at": format_instant(parse_instant(str(at), "at")),
            }
        elif target == "completed":
            if at:
                completed_at = parse_instant(at, "at")
                if completed_at < parse_instant(str(event["ends_at"])):
                    raise ValidationError(
                        f"event {code} cannot complete at {format_instant(completed_at)}"
                        f" before it ends at {event['ends_at']}",
                        code="completed_before_end",
                    )
        elif target == "measured":
            pending = store.fetch_one(
                "SELECT flex_dispatches.code AS code FROM flex_dispatches"
                " WHERE flex_dispatches.event_id = ?"
                " AND flex_dispatches.status NOT IN ('opted_out','failed')"
                " AND NOT EXISTS (SELECT 1 FROM flex_measurements"
                "   WHERE flex_measurements.event_id = flex_dispatches.event_id"
                "   AND flex_measurements.load_id = flex_dispatches.load_id)"
                " ORDER BY flex_dispatches.code LIMIT 1",
                (event["id"],),
            )
            if pending is not None:
                raise ConflictError(
                    f"dispatch {pending['code']} has no measurement;"
                    f" event {code} cannot be measured yet",
                    code="measurement_missing",
                )
            measured = store.fetch_one(
                "SELECT COUNT(*) AS n FROM flex_measurements WHERE event_id = ?",
                (event["id"],),
            )
            if measured is None or int(measured["n"]) == 0:
                raise ConflictError(
                    f"event {code} has no measurements at all",
                    code="measurement_missing",
                )
        elif target == "settled":
            raise ConflictError(
                f"event {code} settles only by confirming its settlement,"
                " not by a direct status move",
                code="settlement_required",
            )
        elif target == "cancelled" and event["status"] == "dispatched":
            live = store.fetch_all(
                "SELECT * FROM flex_dispatches WHERE event_id = ?"
                " AND status IN ('instructed','acknowledged') ORDER BY code",
                (event["id"],),
            )
            for dispatch in live:
                entity.update_row(store, "flex_dispatches", dispatch["id"], {"status": "failed"})
                store.audit(
                    actor,
                    "flexdispatch.status",
                    "flex_dispatch",
                    str(dispatch["code"]),
                    f"{dispatch['status']}->failed (event cancelled)",
                )
        entity.apply_status_change(
            store,
            actor,
            table="flex_events",
            label="flex event",
            row=event,
            target=target,
            transitions=EVENT_TRANSITIONS,
            audit_action="flexevent.status",
            entity="flex_event",
            extra=extra,
        )
        return get_event(store, code)
