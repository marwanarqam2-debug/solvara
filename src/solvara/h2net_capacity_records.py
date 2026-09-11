"""Capacity bookings and gas-day nominations.

Split from ``h2net_capacity`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``h2net_capacity``, which
import surface.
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
from solvara.timeutil import parse_day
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
