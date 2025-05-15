"""Member allocations: splitting a settlement down to each vehicle.

An allocation is one member's share of one confirmed settlement:
the energy that member exported, the minutes it was available, its
gross share of the money and the battery-degradation charge taken
off that share (computed from the pool rate when not stated). The
guards are cumulative, because the failure mode is over-allocation
by instalments: allocated energy may not exceed what the pool
exported, net allocated cents may not exceed the settlement's net
distributable amount, and availability may not exceed the minutes
in the period. Approval is second-person; a held allocation is
parked without being voided, for a member query or a meter dispute.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import v2gagg_members as members
from solvara import v2gagg_settlements as settlements
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import energy_value_cents, ratio_bp, require_non_negative

ALLOCATION_STATUSES = ("pending", "approved", "paid", "held", "void")
ALLOCATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("approved", "held", "void"),
    "approved": ("paid",),
    "paid": (),
    "held": ("pending", "void"),
    "void": (),
}

_SELECT = (
    "SELECT v2gagg_allocations.*, v2gagg_settlements.code AS settlement_code,"
    " v2gagg_settlements.ends_on AS period_ends_on,"
    " v2gagg_settlements.starts_on AS period_starts_on,"
    " v2gagg_members.code AS member_code,"
    " ev_vehicles.code AS vehicle_code,"
    " v2gagg_members.availability_target_bp AS availability_target_bp"
    " FROM v2gagg_allocations"
    " JOIN v2gagg_settlements"
    " ON v2gagg_settlements.id = v2gagg_allocations.settlement_id"
    " JOIN v2gagg_members"
    " ON v2gagg_members.id = v2gagg_allocations.member_id"
    " JOIN ev_vehicles ON ev_vehicles.id = v2gagg_members.vehicle_id"
)
_SPEC: entity.Spec = (
    "code",
    ("settlement", "settlement_code"),
    ("member", "member_code"),
    ("vehicle", "vehicle_code"),
    "exported_wh",
    entity.kwh_field("exported_kwh", "exported_wh"),
    "availability_minutes",
    "gross_share_cents",
    entity.cents_field("gross_share_usd", "gross_share_cents"),
    "degradation_cents",
    entity.cents_field("degradation_usd", "degradation_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
allocation_row = entity.row_lookup(
    _SELECT,
    "v2gagg_allocations",
    "member allocation",
    "v2gagg_allocation_not_found",
)


def period_minutes(row: Row) -> int:
    """Minutes between the settlement period's start and end days."""
    starts = parse_day(str(row["period_starts_on"]), "starts_on")
    ends = parse_day(str(row["period_ends_on"]), "ends_on")
    return (ends - starts).days * 1440


def present_allocation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    net = int(row["gross_share_cents"]) - int(row["degradation_cents"])
    minutes = period_minutes(row)
    availability_bp = ratio_bp(int(row["availability_minutes"]), minutes)
    presented["net_cents"] = net
    presented["net_usd"] = entity.present({"c": net}, (entity.cents_field("usd", "c"),))["usd"]
    presented["period_minutes"] = minutes
    presented["availability_bp"] = availability_bp
    presented["availability_target_bp"] = int(row["availability_target_bp"])
    presented["meets_availability_target"] = availability_bp is not None and availability_bp >= int(
        row["availability_target_bp"]
    )
    return presented


get_allocation = entity.derived_presenter(allocation_row, present_allocation)
list_allocations = entity.presenting_lister(
    "list_allocations",
    _SELECT,
    _SPEC,
    "v2gagg_allocations.code",
    (
        ("settlement_code", "v2gagg_settlements.code", validate.optional_code),
        ("member_code", "v2gagg_members.code", validate.optional_code),
        (
            "status",
            "v2gagg_allocations.status",
            validate.choice_filter(ALLOCATION_STATUSES, "status"),
        ),
    ),
    get_allocation,
)


def add_allocation(
    store: Store,
    actor: str,
    *,
    code: str,
    settlement_code: str,
    member_code: str,
    exported_wh: int,
    availability_minutes: int,
    gross_share_cents: int,
    degradation_cents: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    for value, field in (
        (exported_wh, "exported"),
        (availability_minutes, "availability_minutes"),
        (gross_share_cents, "gross_share"),
    ):
        require_non_negative(value, field)
    if degradation_cents is not None:
        require_non_negative(degradation_cents, "degradation")
    note = validate.optional_text(note, "note")
    with store.transaction():
        settlement = settlements.require_settlement(store, settlement_code, confirmed=True)
        member = members.require_member(store, member_code)
        if member["status"] == "enrolled":
            raise errors.ConflictError(
                f"pool member {member_code} was never activated",
                code="v2gagg_member_not_active",
            )
        if int(member["pool_id"]) != int(settlement["pool_id"]):
            raise errors.ConflictError(
                f"pool member {member_code} does not belong to the"
                f" pool settled by {settlement_code}",
                code="v2gagg_member_wrong_pool",
            )
        pool = store.fetch_one(
            "SELECT degradation_micro_cents_per_kwh FROM v2gagg_pools" " WHERE id = ?",
            (settlement["pool_id"],),
        )
        rate = int(pool["degradation_micro_cents_per_kwh"]) if pool else 0
        degradation = (
            energy_value_cents(exported_wh, rate)
            if degradation_cents is None
            else degradation_cents
        )
        if degradation > gross_share_cents:
            raise errors.ValidationError(
                "degradation charge exceeds the gross share",
                code="v2gagg_degradation_exceeds_share",
            )
        existing = store.fetch_one(
            "SELECT code FROM v2gagg_allocations" " WHERE settlement_id = ? AND member_id = ?",
            (settlement["id"], member["id"]),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"member {member_code} already has allocation"
                f" {existing['code']} in {settlement_code}",
                code="v2gagg_allocation_exists",
            )
        totals = store.fetch_one(
            "SELECT COALESCE(SUM(exported_wh), 0) AS exported,"
            " COALESCE(SUM(gross_share_cents - degradation_cents), 0)"
            " AS net FROM v2gagg_allocations"
            " WHERE settlement_id = ? AND status <> 'void'",
            (settlement["id"],),
        )
        already_exported = int(totals["exported"]) if totals else 0
        already_net = int(totals["net"]) if totals else 0
        if already_exported + exported_wh > int(settlement["exported_wh"]):
            raise errors.ValidationError(
                "allocated energy exceeds the pool's exported energy",
                code="v2gagg_allocation_energy_exceeds_settlement",
            )
        _, _, net_distributable = settlements.money_split(settlement)
        if already_net + gross_share_cents - degradation > net_distributable:
            raise errors.ValidationError(
                "allocated cents exceed the net distributable amount",
                code="v2gagg_allocation_exceeds_net",
            )
        starts = parse_day(str(settlement["starts_on"]), "starts_on")
        ends = parse_day(str(settlement["ends_on"]), "ends_on")
        if availability_minutes > (ends - starts).days * 1440:
            raise errors.ValidationError(
                "availability exceeds the minutes in the period",
                code="v2gagg_availability_exceeds_period",
            )
        return entity.create_row(
            store,
            actor,
            table="v2gagg_allocations",
            label="member allocation",
            values={
                "code": code,
                "settlement_id": settlement["id"],
                "member_id": member["id"],
                "exported_wh": exported_wh,
                "availability_minutes": availability_minutes,
                "gross_share_cents": gross_share_cents,
                "degradation_cents": degradation,
                "status": "pending",
                "created_by": actor,
                "note": note,
            },
            audit_action="v2gaggalloc.add",
            entity="v2gagg_allocation",
            detail=f"{member_code} net {gross_share_cents - degradation}c" f" of {settlement_code}",
            present_row=lambda s, c: get_allocation(s, c),
        )


_ALLOCATION_DECISION = entity.DatedDecision(
    anchor_column="period_ends_on",
    audit_action="v2gaggalloc.status",
    before_code="v2gagg_approved_before_period_end",
    by_column="confirmed_by",
    date_label="confirmed_on",
    decisive="approved",
    entity="v2gagg_allocation",
    label="member allocation",
    message="member allocation {code} was recorded by {actor};" " a second person must approve it",
    on_column="confirmed_on",
    table="v2gagg_allocations",
    transitions=ALLOCATION_TRANSITIONS,
)


def set_allocation_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ALLOCATION_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=allocation_row,
        get_one=get_allocation,
        code=code,
        target=target,
        on=on,
        decision=_ALLOCATION_DECISION,
    )
