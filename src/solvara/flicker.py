"""Shadow-flicker calendars and predicted events.

A calendar is one receptor's flicker allowance for one year: an
annual minute budget and a daily cap (the usual consent shape, e.g.
30 hours a year and 30 minutes a day). Predicted events are the
modelled flicker windows from a named turbine; they may not overlap
each other at a receptor, because flicker from two turbines at the
same minute is still one minute of flicker.

Effective minutes are what count against the budget: cancelled
events count nothing, occurred events count their recorded actual
minutes, and predicted/confirmed events count their window minus
any approved curtailment overlap. A calendar is approved into force
by a second person only once its effective minutes fit the annual
budget and every day fits the daily cap, so curtailment is scheduled
before the calendar goes live, not promised afterwards. Events added
or occurring over budget afterwards are reported, not hidden.
"""

from __future__ import annotations

from datetime import datetime

from solvara import entity, errors, noise, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day, parse_instant
from solvara.units import ratio_bp

CALENDAR_STATUSES = ("draft", "active", "superseded", "closed")

CALENDAR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("superseded", "closed"),
    "superseded": (),
    "closed": (),
}


def window_minutes(starts: datetime, ends: datetime, field: str = "window") -> int:
    """Whole minutes in a window; sub-minute windows are refused."""
    if starts.second or starts.microsecond or ends.second or ends.microsecond:
        raise errors.ValidationError(
            f"{field} must align to whole minutes; flicker is budgeted in minutes",
            code="fractional_minutes",
        )
    if ends <= starts:
        raise errors.ValidationError(f"{field} end must be after start", code="bad_period")
    return int((ends - starts).total_seconds()) // 60


def overlap_minutes(a_start: str, a_end: str, b_start: str, b_end: str) -> int:
    """Whole minutes two stored windows overlap; zero when disjoint."""
    start = max(parse_instant(a_start), parse_instant(b_start))
    end = min(parse_instant(a_end), parse_instant(b_end))
    if end <= start:
        return 0
    return int((end - start).total_seconds()) // 60


_CALENDAR_SELECT = (
    "SELECT flicker_calendars.*, noise_receptors.code AS receptor_code,"
    " sites.code AS site_code FROM flicker_calendars"
    " JOIN noise_receptors ON noise_receptors.id = flicker_calendars.receptor_id"
    " JOIN sites ON sites.id = noise_receptors.site_id"
)
_CALENDAR_SPEC: entity.Spec = (
    "code",
    ("receptor", "receptor_code"),
    ("site", "site_code"),
    "year",
    "annual_budget_minutes",
    "daily_cap_minutes",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
calendar_row = entity.row_lookup(_CALENDAR_SELECT, "flicker_calendars", "flicker calendar")


def curtailment_saved_minutes(store: Store, event: Row) -> int:
    """Approved/executed curtailment overlap minutes for one event.

    Curtailments on one event may not overlap each other (enforced
    when approved), so the overlaps sum without double counting; the
    total is still capped at the event window as a belt-and-braces
    guard against hand-edited data.
    """
    rows = store.fetch_all(
        "SELECT starts_at, ends_at FROM flicker_curtailments"
        " WHERE event_id = ? AND status IN ('approved','executed')",
        (event["id"],),
    )
    saved = sum(
        overlap_minutes(
            str(event["starts_at"]), str(event["ends_at"]), str(r["starts_at"]), str(r["ends_at"])
        )
        for r in rows
    )
    window = event_window_minutes(event)
    return min(saved, window)


def event_window_minutes(event: Row) -> int:
    """Predicted window minutes of one event."""
    starts, ends = str(event["starts_at"]), str(event["ends_at"])
    return overlap_minutes(starts, ends, starts, ends)


def event_effective_minutes(store: Store, event: Row) -> int:
    """Minutes an event counts against its calendar budget."""
    if event["status"] == "cancelled":
        return 0
    if event["status"] == "occurred":
        return int(event["actual_minutes"])
    window = event_window_minutes(event)
    return max(window - curtailment_saved_minutes(store, event), 0)


def calendar_totals(store: Store, calendar: Row) -> dict[str, object]:
    """Budget arithmetic for one calendar, derived from its events."""
    events = store.fetch_all(
        "SELECT * FROM flicker_events WHERE calendar_id = ? ORDER BY starts_at, code",
        (calendar["id"],),
    )
    effective = 0
    occurred = 0
    forecast = 0
    saved = 0
    by_day: dict[str, int] = {}
    counts: dict[str, int] = {}
    for event in events:
        counts[str(event["status"])] = counts.get(str(event["status"]), 0) + 1
        minutes = event_effective_minutes(store, event)
        effective += minutes
        if event["status"] == "occurred":
            occurred += minutes
        elif event["status"] in ("predicted", "confirmed"):
            forecast += minutes
            saved += curtailment_saved_minutes(store, event)
        if minutes:
            day = str(event["starts_at"])[:10]
            by_day[day] = by_day.get(day, 0) + minutes
    budget = int(calendar["annual_budget_minutes"])
    cap = int(calendar["daily_cap_minutes"])
    breach_days = sorted(day for day, minutes in by_day.items() if minutes > cap)
    return {
        "event_count": len(events),
        "predicted_count": counts.get("predicted", 0),
        "confirmed_count": counts.get("confirmed", 0),
        "occurred_count": counts.get("occurred", 0),
        "cancelled_count": counts.get("cancelled", 0),
        "effective_minutes": effective,
        "occurred_minutes": occurred,
        "forecast_minutes": forecast,
        "curtailed_minutes": saved,
        "remaining_minutes": budget - effective,
        "utilisation_bp": ratio_bp(effective, budget),
        "over_budget": effective > budget,
        "max_day_minutes": max(by_day.values(), default=0),
        "daily_breach_days": breach_days,
        "daily_breach_count": len(breach_days),
    }


def present_calendar(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CALENDAR_SPEC)
    presented.update(calendar_totals(store, row))
    return presented


get_calendar = entity.derived_presenter(calendar_row, present_calendar)

list_calendars = entity.presenting_lister(
    "list_calendars",
    _CALENDAR_SELECT,
    _CALENDAR_SPEC,
    "noise_receptors.code, flicker_calendars.year",
    (
        ("receptor_code", "noise_receptors.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "flicker_calendars.status", validate.choice_filter(CALENDAR_STATUSES, "status")),
    ),
    get_calendar,
)


def add_calendar(
    store: Store,
    actor: str,
    *,
    code: str,
    receptor_code: str,
    year: int,
    annual_budget_minutes: int,
    daily_cap_minutes: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    if not 1990 <= year <= 2100:
        raise errors.ValidationError(f"year must be 1990..2100: {year}", code="bad_year")
    if not 1 <= annual_budget_minutes <= 100_000:
        raise errors.ValidationError(
            f"annual_budget_minutes must be 1..100000: {annual_budget_minutes}",
            code="budget_out_of_range",
        )
    if not 1 <= daily_cap_minutes <= 1440:
        raise errors.ValidationError(
            f"daily_cap_minutes must be 1..1440: {daily_cap_minutes}",
            code="budget_out_of_range",
        )
    if daily_cap_minutes > annual_budget_minutes:
        raise errors.ValidationError(
            f"daily cap {daily_cap_minutes} exceeds the annual budget"
            f" {annual_budget_minutes}; the cap could never bind",
            code="cap_above_budget",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        receptor = noise.require_live_receptor(store, receptor_code)
        return entity.create_row(
            store,
            actor,
            table="flicker_calendars",
            label="flicker calendar",
            values={
                "code": code,
                "receptor_id": receptor["id"],
                "year": year,
                "annual_budget_minutes": annual_budget_minutes,
                "daily_cap_minutes": daily_cap_minutes,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="flicker.calendar_add",
            entity="flicker_calendar",
            detail=(
                f"{year} budget {annual_budget_minutes} min, daily cap"
                f" {daily_cap_minutes} min for {receptor_code}"
            ),
            present_row=lambda s, c: get_calendar(s, c),
        )


def set_calendar_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (second person, within budget) -> superseded/closed."""
    target = validate.require_choice(status, CALENDAR_STATUSES, "status")
    day = parse_day(on, "approved_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = calendar_row(store, code)
        entity.check_transition(
            "flicker calendar", code, str(row["status"]), target, CALENDAR_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"flicker calendar {code} was drafted by {actor};"
                " a second person must approve it into force",
            )
            other = store.fetch_one(
                "SELECT code FROM flicker_calendars WHERE receptor_id = ?"
                " AND year = ? AND status = 'active' AND id != ?"
                " ORDER BY code LIMIT 1",
                (row["receptor_id"], row["year"], row["id"]),
            )
            if other is not None:
                raise errors.ConflictError(
                    f"receptor {row['receptor_code']} already has active calendar"
                    f" {other['code']} for {row['year']}; supersede it first",
                    code="calendar_overlap",
                )
            totals = calendar_totals(store, row)
            if totals["over_budget"]:
                raise errors.ConflictError(
                    f"flicker calendar {code} forecasts"
                    f" {totals['effective_minutes']} effective minutes against a"
                    f" {row['annual_budget_minutes']} minute budget; schedule"
                    " curtailment before approving it",
                    code="calendar_over_budget",
                )
            if totals["daily_breach_count"]:
                days = totals["daily_breach_days"]
                first = days[0] if isinstance(days, list) and days else "?"
                raise errors.ConflictError(
                    f"flicker calendar {code} breaches its"
                    f" {row['daily_cap_minutes']} minute daily cap on"
                    f" {totals['daily_breach_count']} day(s), first {first};"
                    " schedule curtailment before approving it",
                    code="calendar_daily_breach",
                )
            extra = {"approved_by": actor, "approved_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="flicker_calendars",
            label="flicker calendar",
            row=row,
            target=target,
            transitions=CALENDAR_TRANSITIONS,
            audit_action="flicker.calendar_status",
            entity="flicker_calendar",
            extra=extra,
        )
        return get_calendar(store, code)
