"""Roaming partners, roaming usage and period settlements.

A roaming partner lets the fleet charge on a third-party network
under one agreement: a commission share of every roaming session's
amount, an agreement window and a lifecycle. Usage records are the
partner's charge detail records for our vehicles, keyed by the
partner's external reference so the same record cannot be imported
twice while live; commission is exact half-up cents snapshotted at
record time, and verification is second-person before the record can
settle. A period settlement gathers every verified, unsettled usage
record starting in its window, snapshots count, energy, gross,
commission and net, and moves those records to settled; confirmation
is second-person, payment is dated, and voiding a draft settlement
returns its records to verified for a corrected re-run.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.ev_vehicles import vehicle_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day, parse_instant
from solvara.units import half_up_div, require_positive
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

from solvara.ev_roaming_records import (
    PARTNER_STATUSES as PARTNER_STATUSES,
    USAGE_STATUSES as USAGE_STATUSES,
    PARTNER_TRANSITIONS as PARTNER_TRANSITIONS,
    USAGE_TRANSITIONS as USAGE_TRANSITIONS,
    _COUNTRY_RE as _COUNTRY_RE,
    _PARTNER_SPEC as _PARTNER_SPEC,
    partner_row as partner_row,
    _partner_totals as _partner_totals,
    get_partner as get_partner,
    list_partners as list_partners,
    add_partner as add_partner,
)


def _partner_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "terminated":
            live = store.fetch_one(
                "SELECT code FROM ev_roaming_usage WHERE partner_id = ?"
                " AND status IN ('recorded','verified') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise ConflictError(
                    f"roaming partner {code} has unsettled usage {live['code']}",
                    code="partner_has_usage",
                )

    return guard


set_partner_status = entity.status_setter(
    PARTNER_STATUSES,
    table="ev_roaming_partners",
    label="roaming partner",
    lookup=partner_row,
    transitions=PARTNER_TRANSITIONS,
    audit_action="roaming.partner_status",
    entity="roaming_partner",
    get_one=get_partner,
    guard_factory=_partner_status_guard,
)


_USAGE_SELECT = (
    "SELECT ev_roaming_usage.*, ev_roaming_partners.code AS partner_code,"
    " ev_vehicles.code AS vehicle_code,"
    " ev_roaming_settlements.code AS settlement_code FROM ev_roaming_usage"
    " JOIN ev_roaming_partners"
    " ON ev_roaming_partners.id = ev_roaming_usage.partner_id"
    " LEFT JOIN ev_vehicles ON ev_vehicles.id = ev_roaming_usage.vehicle_id"
    " LEFT JOIN ev_roaming_settlements"
    " ON ev_roaming_settlements.id = ev_roaming_usage.settlement_id"
)
_USAGE_SPEC: entity.Spec = (
    "code",
    ("partner", "partner_code"),
    ("vehicle", "vehicle_code"),
    ("settlement", "settlement_code"),
    "external_ref",
    "starts_at",
    "ends_at",
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "amount_cents",
    entity.cents_field("amount_usd", "amount_cents"),
    "commission_cents",
    ("net_cents", lambda row: int(row["amount_cents"]) - int(row["commission_cents"])),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
usage_row = entity.row_lookup(_USAGE_SELECT, "ev_roaming_usage", "roaming usage")
get_usage = entity.presenter(usage_row, _USAGE_SPEC)
list_usage = entity.lister(
    "list_usage",
    _USAGE_SELECT,
    _USAGE_SPEC,
    "ev_roaming_usage.starts_at, ev_roaming_usage.code",
    (
        ("partner_code", "ev_roaming_partners.code", optional_code),
        ("vehicle_code", "ev_vehicles.code", optional_code),
        ("status", "ev_roaming_usage.status", choice_filter(USAGE_STATUSES, "status")),
    ),
)


def commission_cents(amount_cents: int, commission_bp: int) -> int:
    """Exact partner commission on one amount, half-up."""
    return half_up_div(amount_cents * commission_bp, 10_000)


def add_usage(
    store: Store,
    actor: str,
    *,
    code: str,
    partner_code: str,
    external_ref: str,
    starts_at: str,
    ends_at: str,
    energy_wh: int,
    amount_cents: int,
    vehicle_code: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    reference = require_name(external_ref, "external_ref")
    require_positive(energy_wh, "energy")
    if amount_cents < 0:
        raise ValidationError("amount must not be negative", code="negative_value")
    starts = parse_instant(starts_at, "starts_at")
    ends = parse_instant(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_period")
    with store.transaction():
        partner = partner_row(store, partner_code)
        if partner["status"] != "active":
            raise ConflictError(
                f"roaming partner {partner_code} is {partner['status']};"
                " usage records need an active agreement",
                code="partner_not_active",
            )
        day = format_instant(starts)[:10]
        if day < str(partner["starts_on"]) or (
            partner["ends_on"] and day >= str(partner["ends_on"])
        ):
            raise ValidationError(
                f"usage on {day} is outside the {partner_code} agreement window",
                code="usage_outside_agreement",
            )
        vehicle_id = vehicle_row(store, vehicle_code)["id"] if vehicle_code else None
        duplicate = store.fetch_one(
            "SELECT code FROM ev_roaming_usage WHERE partner_id = ?"
            " AND external_ref = ? AND status != 'void' ORDER BY code LIMIT 1",
            (partner["id"], reference),
        )
        if duplicate is not None:
            raise ConflictError(
                f"external reference {reference} already recorded as {duplicate['code']}"
                f" for partner {partner_code}",
                code="duplicate_external_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="ev_roaming_usage",
            label="roaming usage",
            values={
                "code": code,
                "partner_id": partner["id"],
                "vehicle_id": vehicle_id,
                "external_ref": reference,
                "starts_at": format_instant(starts),
                "ends_at": format_instant(ends),
                "energy_wh": energy_wh,
                "amount_cents": amount_cents,
                "commission_cents": commission_cents(amount_cents, int(partner["commission_bp"])),
                "status": "recorded",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="roaming.usage_add",
            entity="roaming_usage",
            detail=f"{reference} {energy_wh} Wh via {partner_code}",
            present_row=lambda s, c: get_usage(s, c),
        )


def set_usage_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """Verify usage second-person, or void an unsettled record."""
    target = require_choice(status, USAGE_STATUSES, "status")
    day = parse_day(on, "verified_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = usage_row(store, code)
        entity.check_transition(
            "roaming usage", code, str(row["status"]), target, USAGE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"roaming usage {code} was recorded by {actor};" " a second person must verify it",
            )
            if day < str(row["starts_at"])[:10]:
                raise ValidationError(
                    f"verified_on {day} precedes usage start {str(row['starts_at'])[:10]}",
                    code="verified_before_usage",
                )
            extra = {"verified_by": actor, "verified_on": day}
        if target == "void":
            extra = {"verified_by": None, "verified_on": None}
        entity.apply_status_change(
            store,
            actor,
            table="ev_roaming_usage",
            label="roaming usage",
            row=row,
            target=target,
            transitions=USAGE_TRANSITIONS,
            audit_action="roaming.usage_status",
            entity="roaming_usage",
            extra=extra,
        )
        return get_usage(store, code)
