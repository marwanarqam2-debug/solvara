"""Availability declarations: what an enrolled asset can do today.

Contracted capacity is a promise over a window; availability is
the day-ahead truth inside it. A declaration names one active
enrollment, one day inside its window and the power (and stored
energy) actually available that day, never above the contracted
figures, so derating is recorded exactly instead of dispatch
discovering it. One live declaration per enrollment per day, and
verification is second-person, so the figure a dispatch signal is
judged against cannot be rewritten by its declarer afterwards.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative
from solvara.vpp_enrollments import enrollment_row

AVAILABILITY_STATUSES = entity.RECORDED_VERIFIED_STATUSES
AVAILABILITY_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE

_SELECT = (
    "SELECT vpp_availability.*, vpp_enrollments.code AS enrollment_code,"
    " vpp_enrollments.status AS enrollment_status,"
    " vpp_enrollments.contracted_power_w AS contracted_power_w,"
    " vpp_enrollments.contracted_energy_wh AS contracted_energy_wh,"
    " vpp_enrollments.starts_on AS enrollment_starts_on,"
    " vpp_enrollments.ends_on AS enrollment_ends_on,"
    " vpp_portfolios.code AS portfolio_code,"
    " assets.code AS asset_code FROM vpp_availability"
    " JOIN vpp_enrollments"
    " ON vpp_enrollments.id = vpp_availability.enrollment_id"
    " JOIN vpp_portfolios"
    " ON vpp_portfolios.id = vpp_enrollments.portfolio_id"
    " JOIN assets ON assets.id = vpp_enrollments.asset_id"
)
_SPEC: entity.Spec = (
    "code",
    ("enrollment", "enrollment_code"),
    ("portfolio", "portfolio_code"),
    ("asset", "asset_code"),
    "declared_on",
    "available_power_w",
    entity.kw_field("available_power_kw", "available_power_w"),
    "available_energy_wh",
    entity.kwh_field("available_energy_kwh", "available_energy_wh"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
availability_row = entity.row_lookup(_SELECT, "vpp_availability", "availability declaration")


def present_availability(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    contracted = int(row["contracted_power_w"])
    available = int(row["available_power_w"])
    presented["contracted_power_w"] = contracted
    presented["availability_bp"] = ratio_bp(available, contracted)
    presented["derated_w"] = contracted - available
    presented["fully_available"] = available >= contracted
    return presented


get_availability = entity.derived_presenter(availability_row, present_availability)
list_availability = entity.presenting_lister(
    "list_availability",
    _SELECT,
    _SPEC,
    "vpp_availability.declared_on, vpp_availability.code",
    (
        ("enrollment_code", "vpp_enrollments.code", validate.optional_code),
        ("portfolio_code", "vpp_portfolios.code", validate.optional_code),
        (
            "status",
            "vpp_availability.status",
            validate.choice_filter(AVAILABILITY_STATUSES, "status"),
        ),
    ),
    get_availability,
)


def add_availability(
    store: Store,
    actor: str,
    *,
    code: str,
    enrollment_code: str,
    declared_on: str,
    available_power_w: int,
    available_energy_wh: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(declared_on, "declared_on").isoformat()
    require_non_negative(available_power_w, "available_power")
    require_non_negative(available_energy_wh, "available_energy")
    note = validate.optional_text(note, "note")
    with store.transaction():
        enrollment = enrollment_row(store, enrollment_code)
        if enrollment["status"] != "active":
            raise errors.ConflictError(
                f"VPP enrollment {enrollment_code} is {enrollment['status']};"
                " availability is declared only for an active enrollment",
                code="enrollment_not_active",
            )
        if not str(enrollment["starts_on"]) <= day < str(enrollment["ends_on"]):
            raise errors.ValidationError(
                f"declared_on {day} is outside enrollment {enrollment_code}"
                f" window {enrollment['starts_on']} to {enrollment['ends_on']}",
                code="availability_outside_enrollment",
            )
        if available_power_w > int(enrollment["contracted_power_w"]):
            raise errors.ValidationError(
                f"available_power {available_power_w} W exceeds enrollment"
                f" {enrollment_code} contracted"
                f" {enrollment['contracted_power_w']} W",
                code="availability_exceeds_contracted",
            )
        if available_energy_wh > int(enrollment["contracted_energy_wh"]):
            raise errors.ValidationError(
                f"available_energy {available_energy_wh} Wh exceeds enrollment"
                f" {enrollment_code} contracted"
                f" {enrollment['contracted_energy_wh']} Wh",
                code="availability_energy_exceeds_contracted",
            )
        existing = store.fetch_one(
            "SELECT code FROM vpp_availability WHERE enrollment_id = ?"
            " AND declared_on = ? AND status != 'void'",
            (enrollment["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"enrollment {enrollment_code} already has availability"
                f" declaration {existing['code']} on {day}",
                code="availability_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="vpp_availability",
            label="availability declaration",
            values={
                "code": code,
                "enrollment_id": enrollment["id"],
                "declared_on": day,
                "available_power_w": available_power_w,
                "available_energy_wh": available_energy_wh,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="vppavailability.add",
            entity="vpp_availability",
            detail=f"{enrollment_code} availability on {day}",
            present_row=lambda s, c: get_availability(s, c),
        )


_DECISION = entity.DatedDecision(
    anchor_column="declared_on",
    audit_action="vppavailability.status",
    before_code="verified_before_declared",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="vpp_availability",
    label="availability declaration",
    message="availability declaration {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="vpp_availability",
    transitions=AVAILABILITY_TRANSITIONS,
)


def set_availability_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, AVAILABILITY_STATUSES, "status")
    day_or_today(on, "on")
    return second_person_dated_status(
        store,
        actor,
        lookup=availability_row,
        get_one=get_availability,
        code=code,
        target=target,
        on=on,
        decision=_DECISION,
    )
