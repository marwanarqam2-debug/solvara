"""Service events: instructions against an enrollment and their outcome.

An event instructs an active enrollment to deliver a power level for
a window inside the enrollment dates. The outcome is recorded as
delivered (a positive delivered power, at most the enrolled capacity;
over-delivery against the instruction is allowed up to capacity) or
failed (nothing delivered). A second person — neither the instructor
nor the recorder — verifies the outcome; only verified events earn
utilisation revenue or incur shortfall penalties.
"""

from __future__ import annotations

from datetime import datetime, time, timezone

from solvara import entity, validate
from solvara.enrollments import enrollment_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_stamp, parse_day, parse_instant, require_period
from solvara.units import format_bp, ratio_bp, require_positive

EVENT_STATUSES = ("instructed", "delivered", "failed", "verified")

_SELECT = (
    "SELECT service_events.*, service_enrollments.code AS enrollment_code,"
    " service_enrollments.capacity_w AS capacity_w, sites.code AS site_code,"
    " ancillary_products.code AS product_code"
    " FROM service_events"
    " JOIN service_enrollments ON service_enrollments.id = service_events.enrollment_id"
    " JOIN sites ON sites.id = service_enrollments.site_id"
    " JOIN ancillary_products ON ancillary_products.id = service_enrollments.product_id"
)


def _performance_bp(row: Row) -> int | None:
    if row["delivered_w"] is None:
        return None
    return ratio_bp(int(row["delivered_w"]), int(row["instructed_w"]))


_SPEC: entity.Spec = (
    "code",
    ("enrollment", "enrollment_code"),
    ("site", "site_code"),
    ("product", "product_code"),
    "starts_at",
    "ends_at",
    "instructed_w",
    entity.kw_field("instructed_kw", "instructed_w"),
    "delivered_w",
    entity.kw_field("delivered_kw", "delivered_w", optional=True),
    ("performance_bp", _performance_bp),
    ("performance_percent", lambda r: format_bp(_performance_bp(r))),
    "status",
    "created_by",
    "recorded_by",
    "verified_by",
    "verified_at",
    "note",
)
event_row = entity.row_lookup(_SELECT, "service_events", "service event")
get_event = entity.presenter(event_row, _SPEC)


def list_events(
    store: Store,
    *,
    enrollment_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    period_from: str | None = None,
    period_to: str | None = None,
) -> list[Payload]:
    """Service events, optionally only those starting in a window."""
    enrollment_code = validate.optional_code(enrollment_code, "enrollment")
    site_code = validate.optional_code(site_code, "site")
    status = validate.optional_choice(status, EVENT_STATUSES, "status")
    start = parse_instant(period_from, "from") if period_from else None
    end = parse_instant(period_to, "to") if period_to else None
    if start is not None and end is not None:
        require_period(start, end, "service event list period")
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR service_enrollments.code = ?)"
        " AND (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR service_events.status = ?)"
        " AND (? IS NULL OR service_events.starts_at >= ?)"
        " AND (? IS NULL OR service_events.starts_at < ?)"
        " ORDER BY service_events.starts_at, service_events.code",
        (
            enrollment_code,
            enrollment_code,
            site_code,
            site_code,
            status,
            status,
            format_instant(start) if start else None,
            format_instant(start) if start else None,
            format_instant(end) if end else None,
            format_instant(end) if end else None,
        ),
    )
    return entity.present_all(rows, _SPEC)


def _day_start(day_text: str) -> datetime:
    return datetime.combine(parse_day(day_text), time.min, tzinfo=timezone.utc)


def add_event(
    store: Store,
    actor: str,
    *,
    code: str,
    enrollment_code: str,
    starts_at: str,
    ends_at: str,
    instructed_w: int,
    note: str = "",
) -> Payload:
    """Instruct an active enrollment for one window inside its dates."""
    code = validate.require_code(code)
    require_positive(instructed_w, "instructed")
    start = parse_instant(starts_at, "starts_at")
    end = parse_instant(ends_at, "ends_at")
    require_period(start, end, "service event")
    note = validate.optional_text(note, "note")
    with store.transaction():
        enrollment = enrollment_row(store, enrollment_code)
        if enrollment["status"] != "active":
            raise ConflictError(
                f"enrollment {enrollment_code} is {enrollment['status']}, not active",
                code="enrollment_not_active",
            )
        if instructed_w > int(enrollment["capacity_w"]):
            raise ConflictError(
                f"instructed {instructed_w} W exceeds enrolled capacity"
                f" {enrollment['capacity_w']} W",
                code="instructed_over_capacity",
            )
        window_start = _day_start(str(enrollment["starts_on"]))
        window_end = _day_start(str(enrollment["ends_on"]))
        if start < window_start or end > window_end:
            raise ConflictError(
                f"service event lies outside enrollment {enrollment_code} window"
                f" {enrollment['starts_on']}..{enrollment['ends_on']}",
                code="event_outside_enrollment",
            )
        overlap = store.fetch_one(
            "SELECT code FROM service_events WHERE enrollment_id = ?"
            " AND starts_at < ? AND ? < ends_at LIMIT 1",
            (enrollment["id"], format_instant(end), format_instant(start)),
        )
        if overlap is not None:
            raise ConflictError(
                f"service event overlaps {overlap['code']} on the same enrollment",
                code="service_event_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="service_events",
            label="service event",
            values={
                "code": code,
                "enrollment_id": enrollment["id"],
                "starts_at": format_instant(start),
                "ends_at": format_instant(end),
                "instructed_w": instructed_w,
                "delivered_w": None,
                "status": "instructed",
                "created_by": actor,
                "note": note,
            },
            audit_action="serviceevent.add",
            entity="service_event",
            detail=f"{enrollment_code} instructed_w={instructed_w}",
            lookup=event_row,
            spec=_SPEC,
        )


def _record_outcome(store: Store, actor: str, code: str, target: str, delivered_w: int) -> Payload:
    def guard(row: Row) -> None:
        if delivered_w > int(row["capacity_w"]):
            raise ConflictError(
                f"delivered {delivered_w} W exceeds enrolled capacity {row['capacity_w']} W",
                code="delivered_over_capacity",
            )

    return entity.transitioned(
        store,
        actor,
        lookup=event_row,
        code=code,
        spec=_SPEC,
        table="service_events",
        label="service event",
        allowed_from=("instructed",),
        target=target,
        entity="service_event",
        audit_action=f"serviceevent.{target}",
        guard=guard,
        extra={"delivered_w": delivered_w, "recorded_by": actor},
        audit_detail=f"delivered_w={delivered_w}",
    )


def deliver_event(store: Store, actor: str, code: str, delivered_w: int) -> Payload:
    """Record positive delivery against an instruction (zero is a failure)."""
    if delivered_w <= 0:
        raise ValidationError(
            "delivered must be positive; record a failure for zero delivery",
            code="non_positive_value",
        )
    return _record_outcome(store, actor, code, "delivered", delivered_w)


def fail_event(store: Store, actor: str, code: str) -> Payload:
    """Record that an instructed event delivered nothing."""
    return _record_outcome(store, actor, code, "failed", 0)


def verify_event(store: Store, actor: str, code: str) -> Payload:
    """Verify a recorded outcome; instructor and recorder are both barred."""

    def guard(row: Row) -> None:
        entity.require_second_person(
            row["recorded_by"], actor, "the recorder cannot verify their own service event"
        )
        entity.require_second_person(
            row["created_by"], actor, "the instructor cannot verify their own service event"
        )

    return entity.transitioned(
        store,
        actor,
        lookup=event_row,
        code=code,
        spec=_SPEC,
        table="service_events",
        label="service event",
        allowed_from=("delivered", "failed"),
        target="verified",
        entity="service_event",
        audit_action="serviceevent.verify",
        guard=guard,
        extra={"verified_by": actor, "verified_at": now_stamp()},
    )
