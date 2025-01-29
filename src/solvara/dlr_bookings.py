"""Transmission capacity bookings against the dynamic rating.

Counterparties book megawatts of corridor capacity for a window at
a price per kilowatt. Confirmation is second-person and is the
moment capacity is actually sold: overlapping confirmed bookings
on the line, plus this one, must fit inside the booking ceiling —
the latest verified dynamic rating, or the static rating while no
assessment has been verified. That is the whole point of DLR
operations: on a cool windy day the ceiling rises and more
capacity can be sold; on a hot still day it falls and the same
booking is refused instead of overloading the conductor.
"""

from __future__ import annotations

from solvara import dlr_assessments as assessments
from solvara import dlr_lines as lines
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, require_non_negative, require_positive

BOOKING_STATUSES = ("draft", "confirmed", "completed", "cancelled")
BOOKING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT dlr_bookings.*, dlr_lines.code AS line_code,"
    " dlr_lines.status AS line_status FROM dlr_bookings"
    " JOIN dlr_lines ON dlr_lines.id = dlr_bookings.line_id"
)
_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    "line_status",
    "counterparty",
    "starts_on",
    "ends_on",
    "capacity_w",
    entity.kw_field("capacity_kw", "capacity_w"),
    "price_cents_per_kw",
    entity.cents_field("price_per_kw_usd", "price_cents_per_kw"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
booking_row = entity.row_lookup(
    _SELECT, "dlr_bookings", "capacity booking", "dlr_booking_not_found"
)


def present_booking(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["amount_cents"] = half_up_div(
        int(row["capacity_w"]) * int(row["price_cents_per_kw"]), 1000
    )
    return presented


get_booking = entity.derived_presenter(booking_row, present_booking)
list_bookings = entity.presenting_lister(
    "list_bookings",
    _SELECT,
    _SPEC,
    "dlr_bookings.starts_on, dlr_bookings.code",
    (
        ("line_code", "dlr_lines.code", validate.optional_code),
        ("status", "dlr_bookings.status", validate.choice_filter(BOOKING_STATUSES, "status")),
    ),
    get_booking,
)


def add_booking(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    counterparty: str,
    starts_on: str,
    ends_on: str,
    capacity_w: int,
    price_cents_per_kw: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    counterparty = validate.require_name(counterparty, "counterparty")
    starts = parse_day(starts_on, "starts_on").isoformat()
    ends = parse_day(ends_on, "ends_on").isoformat()
    if ends <= starts:
        raise errors.ValidationError(
            "ends_on must fall after starts_on", code="dlr_booking_window_invalid"
        )
    require_positive(capacity_w, "capacity")
    require_non_negative(price_cents_per_kw, "price_per_kw")
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = lines.require_line(store, line_code)
        if capacity_w > int(line["emergency_rating_w"]):
            raise errors.ValidationError(
                "capacity exceeds the line emergency rating",
                code="dlr_booking_above_emergency",
            )
        return entity.create_row(
            store,
            actor,
            table="dlr_bookings",
            label="capacity booking",
            values={
                "code": code,
                "line_id": line["id"],
                "counterparty": counterparty,
                "starts_on": starts,
                "ends_on": ends,
                "capacity_w": capacity_w,
                "price_cents_per_kw": price_cents_per_kw,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="dlrbook.add",
            entity="dlr_booking",
            detail=f"{line_code} {capacity_w}W {starts}..{ends} for {counterparty}",
            present_row=lambda s, c: get_booking(s, c),
        )


def set_booking_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, BOOKING_STATUSES, "status")
    confirmed_on = day_or_today(on, "on") if target == "confirmed" else None
    if on is not None and target != "confirmed":
        parse_day(on, "on")
    with store.transaction():
        row: Row = booking_row(store, code)

        def guard() -> None:
            if target != "confirmed":
                return
            entity.require_second_person(
                row["created_by"],
                actor,
                "the person who drafted the booking cannot confirm it",
            )
            if str(confirmed_on) < str(row["starts_on"]):
                raise errors.ValidationError(
                    "confirmation date precedes starts_on",
                    code="dlr_confirmed_before_start",
                )
            line = lines.require_line(store, str(row["line_code"]), active=True)
            ceiling_w, source = assessments.verified_ceiling_w(store, line)
            booked = store.fetch_one(
                "SELECT COALESCE(SUM(capacity_w), 0) AS total"
                " FROM dlr_bookings WHERE line_id = ?"
                " AND status = 'confirmed' AND id <> ?"
                " AND starts_on < ? AND ends_on > ?",
                (row["line_id"], row["id"], row["ends_on"], row["starts_on"]),
            )
            already = int(booked["total"]) if booked is not None else 0
            if already + int(row["capacity_w"]) > ceiling_w:
                basis = f"verified assessment {source}" if source else "the static rating"
                raise errors.ConflictError(
                    f"capacity booking {code} would take confirmed"
                    f" bookings to {already + int(row['capacity_w'])}W,"
                    f" above the {ceiling_w}W ceiling from {basis}",
                    code="dlr_capacity_exceeded",
                )

        extra: dict[str, object] = {}
        if target == "confirmed":
            extra = {"confirmed_by": actor, "confirmed_on": confirmed_on}
        entity.apply_status_change(
            store,
            actor,
            table="dlr_bookings",
            label="capacity booking",
            row=row,
            target=target,
            transitions=BOOKING_TRANSITIONS,
            audit_action="dlrbook.status",
            entity="dlr_booking",
            guard=guard,
            extra=extra,
        )
        return get_booking(store, code)
