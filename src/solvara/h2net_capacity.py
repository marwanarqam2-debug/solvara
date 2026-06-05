"""Capacity bookings and gas-day nominations.

A booking reserves daily capacity on one pipeline for a shipper
over a date range at a per-tonne tariff. Firm bookings activate
only while the overlapping firm total fits the pipeline flow cap;
interruptible bookings may oversell the cap but never exceed it
singly. Nominations name a gas day inside the booking period and
move draft -> submitted -> confirmed/rejected (second person
decides) or cancelled; confirmation re-checks that the booking's
confirmed total for the day fits its booked capacity and the
pipeline's confirmed total fits its flow cap. Contract value is
exact cents from capacity, days and tariff, half-up once.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.entity_lifecycle import (
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
)
from solvara.h2net_pipeline import require_active_pipeline, require_live_pipeline
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import mass_value_cents, ratio_bp, require_non_negative, require_positive

BOOKING_KINDS = ("firm", "interruptible")
BOOKING_STATUSES = DRAFT_STATUSES
BOOKING_TRANSITIONS = DRAFT_LIFECYCLE
NOMINATION_STATUSES = ("draft", "submitted", "confirmed", "rejected", "cancelled")
NOMINATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("submitted", "cancelled"),
    "submitted": ("confirmed", "rejected", "cancelled"),
    "confirmed": ("cancelled",),
    "rejected": (),
    "cancelled": (),
}

_BOOKING_SELECT = (
    "SELECT h2n_bookings.*, h2n_pipelines.code AS pipeline_code,"
    " h2n_pipelines.status AS pipeline_status,"
    " h2n_pipelines.max_flow_grams_per_day AS pipeline_max_flow"
    " FROM h2n_bookings"
    " JOIN h2n_pipelines ON h2n_pipelines.id = h2n_bookings.pipeline_id"
)
_BOOKING_SPEC: entity.Spec = (
    "code",
    ("pipeline", "pipeline_code"),
    "shipper",
    "kind",
    "capacity_grams_per_day",
    entity.kg_field("capacity_kg_per_day", "capacity_grams_per_day"),
    "starts_on",
    "ends_on",
    "tariff_cents_per_tonne",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
booking_row = entity.row_lookup(_BOOKING_SELECT, "h2n_bookings", "capacity booking")
require_live_booking = entity.status_guard(
    booking_row,
    "capacity booking",
    forbidden={
        "expired": ("booking_expired", "has expired"),
        "terminated": ("booking_terminated", "is terminated"),
    },
)


def present_booking(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _BOOKING_SPEC)
    days = (parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))).days
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COALESCE(SUM(quantity_grams), 0) FROM h2n_nominations"
            "   WHERE booking_id = ? AND status = 'confirmed') AS confirmed,"
            " (SELECT COUNT(*) FROM h2n_nominations WHERE booking_id = ?"
            "   AND status IN ('draft','submitted')) AS open_nominations,"
            " (SELECT COUNT(*) FROM h2n_nominations WHERE booking_id = ?"
            "   AND status = 'confirmed') AS confirmed_count",
            (row["id"],) * 3,
        )
    )
    contract_grams = int(row["capacity_grams_per_day"]) * days
    presented["days"] = days
    presented["contract_grams"] = contract_grams
    presented["value_cents"] = mass_value_cents(contract_grams, int(row["tariff_cents_per_tonne"]))
    presented["confirmed_grams"] = int(totals["confirmed"])
    presented["confirmed_bp_of_contract"] = ratio_bp(int(totals["confirmed"]), contract_grams)
    presented["open_nominations"] = int(totals["open_nominations"])
    presented["confirmed_nominations"] = int(totals["confirmed_count"])
    presented["capacity_share_bp"] = ratio_bp(
        int(row["capacity_grams_per_day"]), int(row["pipeline_max_flow"])
    )
    return presented


get_booking = entity.derived_presenter(booking_row, present_booking)
list_bookings = entity.presenting_lister(
    "list_bookings",
    _BOOKING_SELECT,
    _BOOKING_SPEC,
    "h2n_bookings.starts_on, h2n_bookings.code",
    (
        ("pipeline_code", "h2n_pipelines.code", validate.optional_code),
        ("shipper", "h2n_bookings.shipper", validate.name_filter("shipper")),
        ("status", "h2n_bookings.status", validate.choice_filter(BOOKING_STATUSES, "status")),
        ("kind", "h2n_bookings.kind", validate.choice_filter(BOOKING_KINDS, "kind")),
    ),
    get_booking,
)


def add_booking(
    store: Store,
    actor: str,
    *,
    code: str,
    pipeline_code: str,
    shipper: str,
    kind: str,
    capacity_grams_per_day: int,
    starts_on: str,
    ends_on: str,
    tariff_cents_per_tonne: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    shipper = validate.require_name(shipper, "shipper")
    kind = validate.require_choice(kind, BOOKING_KINDS, "kind")
    require_positive(capacity_grams_per_day, "capacity")
    starts = parse_day(starts_on, "starts_on").isoformat()
    ends = parse_day(ends_on, "ends_on").isoformat()
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_on {ends} must be after starts_on {starts}",
            code="booking_period_inverted",
        )
    require_non_negative(tariff_cents_per_tonne, "tariff")
    note = validate.optional_text(note, "note")
    with store.transaction():
        pipeline = require_live_pipeline(store, pipeline_code)
        if capacity_grams_per_day > int(pipeline["max_flow_grams_per_day"]):
            raise errors.ValidationError(
                f"capacity {capacity_grams_per_day} g/day exceeds pipeline"
                f" {pipeline_code} cap {pipeline['max_flow_grams_per_day']} g/day",
                code="booking_exceeds_pipeline_flow",
            )
        return entity.create_row(
            store,
            actor,
            table="h2n_bookings",
            label="capacity booking",
            values={
                "code": code,
                "pipeline_id": pipeline["id"],
                "shipper": shipper,
                "kind": kind,
                "capacity_grams_per_day": capacity_grams_per_day,
                "starts_on": starts,
                "ends_on": ends,
                "tariff_cents_per_tonne": tariff_cents_per_tonne,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="h2booking.add",
            entity="h2n_booking",
            detail=f"{kind} {capacity_grams_per_day} g/day for {shipper} on {pipeline_code}",
            present_row=lambda s, c: get_booking(s, c),
        )


def _booking_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            require_active_pipeline(store, str(row["pipeline_code"]))
            if row["kind"] == "firm":
                overlapping = entity.require_written(
                    store.fetch_one(
                        "SELECT COALESCE(SUM(capacity_grams_per_day), 0) AS total"
                        " FROM h2n_bookings WHERE pipeline_id = ? AND kind = 'firm'"
                        " AND status = 'active' AND id != ?"
                        " AND starts_on < ? AND ? < ends_on",
                        (row["pipeline_id"], row["id"], row["ends_on"], row["starts_on"]),
                    )
                )
                total = int(overlapping["total"]) + int(row["capacity_grams_per_day"])
                if total > int(row["pipeline_max_flow"]):
                    raise errors.ConflictError(
                        f"firm bookings on pipeline {row['pipeline_code']} would"
                        f" total {total} g/day, above its"
                        f" {row['pipeline_max_flow']} g/day cap",
                        code="firm_capacity_oversold",
                    )
        if target == "terminated":
            found = store.fetch_one(
                "SELECT code FROM h2n_nominations WHERE booking_id = ?"
                " AND status IN ('draft','submitted','confirmed')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"capacity booking {code} still has open nomination {found['code']}",
                    code="booking_nominations_open",
                )

    return guard


set_booking_status = entity.status_setter(
    BOOKING_STATUSES,
    table="h2n_bookings",
    label="capacity booking",
    lookup=booking_row,
    transitions=BOOKING_TRANSITIONS,
    audit_action="h2booking.status",
    entity="h2n_booking",
    get_one=get_booking,
    guard_factory=_booking_guard,
    expires_on="ends_on",
)

_NOMINATION_SELECT = (
    "SELECT h2n_nominations.*, h2n_bookings.code AS booking_code,"
    " h2n_bookings.shipper AS shipper, h2n_bookings.kind AS booking_kind,"
    " h2n_bookings.status AS booking_status,"
    " h2n_bookings.capacity_grams_per_day AS booking_capacity,"
    " h2n_bookings.starts_on AS booking_starts_on,"
    " h2n_bookings.ends_on AS booking_ends_on,"
    " h2n_pipelines.code AS pipeline_code,"
    " h2n_pipelines.max_flow_grams_per_day AS pipeline_max_flow"
    " FROM h2n_nominations"
    " JOIN h2n_bookings ON h2n_bookings.id = h2n_nominations.booking_id"
    " JOIN h2n_pipelines ON h2n_pipelines.id = h2n_bookings.pipeline_id"
)
_NOMINATION_SPEC: entity.Spec = (
    "code",
    ("booking", "booking_code"),
    ("pipeline", "pipeline_code"),
    "shipper",
    "booking_kind",
    "gas_day",
    "quantity_grams",
    entity.kg_field("quantity_kg", "quantity_grams"),
    "entry_point",
    "exit_point",
    "status",
    "created_by",
    "decided_by",
    "decided_on",
    *entity.SPEC_TAIL,
)
nomination_row = entity.row_lookup(_NOMINATION_SELECT, "h2n_nominations", "nomination")


def present_nomination(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _NOMINATION_SPEC)
    presented["booking_capacity_bp"] = ratio_bp(
        int(row["quantity_grams"]), int(row["booking_capacity"])
    )
    return presented


get_nomination = entity.derived_presenter(nomination_row, present_nomination)
list_nominations = entity.presenting_lister(
    "list_nominations",
    _NOMINATION_SELECT,
    _NOMINATION_SPEC,
    "h2n_nominations.gas_day, h2n_nominations.code",
    (
        ("booking_code", "h2n_bookings.code", validate.optional_code),
        ("pipeline_code", "h2n_pipelines.code", validate.optional_code),
        (
            "status",
            "h2n_nominations.status",
            validate.choice_filter(NOMINATION_STATUSES, "status"),
        ),
    ),
    get_nomination,
)


def _check_nomination_day(booking: Row, gas_day: str, quantity_grams: int) -> None:
    if not str(booking["starts_on"]) <= gas_day < str(booking["ends_on"]):
        raise errors.ValidationError(
            f"gas_day {gas_day} is outside booking {booking['code']} period"
            f" {booking['starts_on']} to {booking['ends_on']}",
            code="nomination_outside_booking",
        )
    if quantity_grams > int(booking["capacity_grams_per_day"]):
        raise errors.ValidationError(
            f"quantity {quantity_grams} g exceeds booking {booking['code']}"
            f" capacity {booking['capacity_grams_per_day']} g/day",
            code="nomination_exceeds_booking",
        )


def add_nomination(
    store: Store,
    actor: str,
    *,
    code: str,
    booking_code: str,
    gas_day: str,
    quantity_grams: int,
    entry_point: str,
    exit_point: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(gas_day, "gas_day").isoformat()
    require_positive(quantity_grams, "quantity")
    entry_point = validate.require_name(entry_point, "entry_point")
    exit_point = validate.require_name(exit_point, "exit_point")
    if entry_point == exit_point:
        raise errors.ValidationError(
            "entry_point and exit_point must differ", code="nomination_points_same"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        booking = require_live_booking(store, booking_code)
        _check_nomination_day(booking, day, quantity_grams)
        return entity.create_row(
            store,
            actor,
            table="h2n_nominations",
            label="nomination",
            values={
                "code": code,
                "booking_id": booking["id"],
                "gas_day": day,
                "quantity_grams": quantity_grams,
                "entry_point": entry_point,
                "exit_point": exit_point,
                "status": "draft",
                "created_by": actor,
                "decided_by": None,
                "decided_on": None,
                "note": note,
            },
            audit_action="h2nomination.add",
            entity="h2n_nomination",
            detail=f"{quantity_grams} g on {booking_code} for {day}",
            present_row=lambda s, c: get_nomination(s, c),
        )


def set_nomination_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, NOMINATION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = nomination_row(store, code)
        entity.check_transition(
            "nomination", code, str(row["status"]), target, NOMINATION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("submitted", "confirmed"):
            if row["booking_status"] != "active":
                raise errors.ConflictError(
                    f"capacity booking {row['booking_code']} is {row['booking_status']};"
                    " nominations need an active booking",
                    code="booking_not_active",
                )
            require_active_pipeline(store, str(row["pipeline_code"]))
            booking = booking_row(store, str(row["booking_code"]))
            _check_nomination_day(booking, str(row["gas_day"]), int(row["quantity_grams"]))
        if target in ("confirmed", "rejected"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"nomination {code} was created by {actor};" " a second person must decide it",
            )
            if day > str(row["gas_day"]):
                raise errors.ValidationError(
                    f"decided_on {day} is after gas_day {row['gas_day']}",
                    code="nomination_decided_late",
                )
            extra = {"decided_by": actor, "decided_on": day}
        if target == "confirmed":
            booking_day = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(quantity_grams), 0) AS total"
                    " FROM h2n_nominations WHERE booking_id = ? AND gas_day = ?"
                    " AND status = 'confirmed' AND code != ?",
                    (row["booking_id"], row["gas_day"], code),
                )
            )
            if int(booking_day["total"]) + int(row["quantity_grams"]) > int(
                row["booking_capacity"]
            ):
                raise errors.ConflictError(
                    f"confirmed nominations on booking {row['booking_code']} for"
                    f" {row['gas_day']} would total"
                    f" {int(booking_day['total']) + int(row['quantity_grams'])} g,"
                    f" above its {row['booking_capacity']} g/day capacity",
                    code="nomination_exceeds_booking_day",
                )
            pipeline_day = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(h2n_nominations.quantity_grams), 0) AS total"
                    " FROM h2n_nominations"
                    " JOIN h2n_bookings ON h2n_bookings.id = h2n_nominations.booking_id"
                    " WHERE h2n_bookings.pipeline_id = ?"
                    " AND h2n_nominations.gas_day = ?"
                    " AND h2n_nominations.status = 'confirmed'"
                    " AND h2n_nominations.code != ?",
                    (
                        booking_row(store, str(row["booking_code"]))["pipeline_id"],
                        row["gas_day"],
                        code,
                    ),
                )
            )
            if int(pipeline_day["total"]) + int(row["quantity_grams"]) > int(
                row["pipeline_max_flow"]
            ):
                raise errors.ConflictError(
                    f"confirmed nominations on pipeline {row['pipeline_code']} for"
                    f" {row['gas_day']} would total"
                    f" {int(pipeline_day['total']) + int(row['quantity_grams'])} g,"
                    f" above its {row['pipeline_max_flow']} g/day cap",
                    code="nomination_exceeds_pipeline_day",
                )
        entity.apply_status_change(
            store,
            actor,
            table="h2n_nominations",
            label="nomination",
            row=row,
            target=target,
            transitions=NOMINATION_TRANSITIONS,
            audit_action="h2nomination.status",
            entity="h2n_nomination",
            extra=extra,
        )
        return get_nomination(store, code)
