"""Aggregator pool members: enrolled vehicles and their limits.

Enrolling a vehicle records the terms the aggregator may trade
against: an export limit no higher than the vehicle's own discharge
rating, a state-of-charge floor dispatch must respect so the driver
always keeps range, and an availability target the settlement layer
later measures the member against. Only V2G-capable, active vehicles
enrol, and a vehicle may sit in one pool at a time -- the same
battery cannot be sold to two aggregators in the same hour.
Activation is second-person, so whoever enrolled a vehicle cannot
also put it into the market. Withdrawing is refused while an
allocation for the member is still unpaid.
"""

from __future__ import annotations

from solvara import entity, errors, ev_vehicles, validate
from solvara import v2gagg_pools as pools
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, require_positive

MEMBER_STATUSES = ("enrolled", "active", "suspended", "withdrawn")
MEMBER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "enrolled": ("active", "withdrawn"),
    "active": ("suspended", "withdrawn"),
    "suspended": ("active", "withdrawn"),
    "withdrawn": (),
}

_SELECT = (
    "SELECT v2gagg_members.*, v2gagg_pools.code AS pool_code,"
    " v2gagg_pools.status AS pool_status,"
    " ev_vehicles.code AS vehicle_code,"
    " ev_vehicles.battery_capacity_wh AS battery_capacity_wh,"
    " ev_vehicles.max_discharge_w AS max_discharge_w"
    " FROM v2gagg_members"
    " JOIN v2gagg_pools ON v2gagg_pools.id = v2gagg_members.pool_id"
    " JOIN ev_vehicles ON ev_vehicles.id = v2gagg_members.vehicle_id"
)
_SPEC: entity.Spec = (
    "code",
    ("pool", "pool_code"),
    "pool_status",
    ("vehicle", "vehicle_code"),
    "enrolled_on",
    "export_limit_w",
    entity.kw_field("export_limit_kw", "export_limit_w"),
    "soc_floor_bp",
    entity.bp_field("soc_floor_percent", "soc_floor_bp"),
    "availability_target_bp",
    entity.bp_field("availability_target_percent", "availability_target_bp"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
member_row = entity.row_lookup(_SELECT, "v2gagg_members", "pool member", "v2gagg_member_not_found")


def present_member(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    capacity = int(row["battery_capacity_wh"])
    floor_wh = half_up_div(capacity * int(row["soc_floor_bp"]), 10_000)
    presented["battery_capacity_wh"] = capacity
    presented["soc_floor_wh"] = floor_wh
    presented["tradable_wh"] = capacity - floor_wh
    presented["vehicle_max_discharge_w"] = int(row["max_discharge_w"])
    presented["export_headroom_w"] = int(row["max_discharge_w"]) - int(row["export_limit_w"])
    return presented


get_member = entity.derived_presenter(member_row, present_member)
list_members = entity.presenting_lister(
    "list_members",
    _SELECT,
    _SPEC,
    "v2gagg_members.code",
    (
        ("pool_code", "v2gagg_pools.code", validate.optional_code),
        ("vehicle_code", "ev_vehicles.code", validate.optional_code),
        ("status", "v2gagg_members.status", validate.choice_filter(MEMBER_STATUSES, "status")),
    ),
    get_member,
)


def require_member(store: Store, code: str, *, active: bool = False) -> Row:
    """Member row for an allocation; optionally only an active member."""
    row = member_row(store, code)
    if active and row["status"] != "active":
        raise errors.ConflictError(
            f"pool member {code} is {row['status']}, not active",
            code="v2gagg_member_not_active",
        )
    if row["status"] == "withdrawn":
        raise errors.ConflictError(
            f"pool member {code} is withdrawn", code="v2gagg_member_withdrawn"
        )
    return row


def add_member(
    store: Store,
    actor: str,
    *,
    code: str,
    pool_code: str,
    vehicle_code: str,
    enrolled_on: str,
    export_limit_w: int,
    soc_floor_bp: int,
    availability_target_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    enrolled = parse_day(enrolled_on, "enrolled_on").isoformat()
    require_positive(export_limit_w, "export_limit")
    if not 0 <= soc_floor_bp <= 9000:
        raise errors.ValidationError(
            "state-of-charge floor must be between 0% and 90%",
            code="v2gagg_soc_floor_out_of_range",
        )
    if not 0 <= availability_target_bp <= 10_000:
        raise errors.ValidationError(
            "availability target must be between 0% and 100%",
            code="v2gagg_availability_target_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        pool = pools.require_pool(store, pool_code)
        if pool["status"] == "suspended":
            raise errors.ConflictError(
                f"aggregator pool {pool_code} is suspended;" " enrolment is paused",
                code="v2gagg_pool_not_active",
            )
        vehicle = ev_vehicles.vehicle_row(store, vehicle_code)
        if not int(vehicle["v2g_capable"]):
            raise errors.ConflictError(
                f"vehicle {vehicle_code} is not V2G-capable",
                code="v2gagg_vehicle_not_v2g",
            )
        if vehicle["status"] != "active":
            raise errors.ConflictError(
                f"vehicle {vehicle_code} is {vehicle['status']}, not active",
                code="v2gagg_vehicle_not_active",
            )
        if export_limit_w > int(vehicle["max_discharge_w"]):
            raise errors.ValidationError(
                "export limit exceeds the vehicle's discharge rating",
                code="v2gagg_export_above_vehicle_rating",
            )
        elsewhere = store.fetch_one(
            "SELECT v2gagg_pools.code AS pool_code FROM v2gagg_members"
            " JOIN v2gagg_pools ON v2gagg_pools.id = v2gagg_members.pool_id"
            " WHERE v2gagg_members.vehicle_id = ?"
            " AND v2gagg_members.status <> 'withdrawn'",
            (vehicle["id"],),
        )
        if elsewhere is not None:
            raise errors.ConflictError(
                f"vehicle {vehicle_code} already belongs to pool" f" {elsewhere['pool_code']}",
                code="v2gagg_vehicle_already_enrolled",
            )
        return entity.create_row(
            store,
            actor,
            table="v2gagg_members",
            label="pool member",
            values={
                "code": code,
                "pool_id": pool["id"],
                "vehicle_id": vehicle["id"],
                "enrolled_on": enrolled,
                "export_limit_w": export_limit_w,
                "soc_floor_bp": soc_floor_bp,
                "availability_target_bp": availability_target_bp,
                "status": "enrolled",
                "created_by": actor,
                "note": note,
            },
            audit_action="v2gaggmember.add",
            entity="v2gagg_member",
            detail=f"{vehicle_code} into {pool_code} at {export_limit_w}W",
            present_row=lambda s, c: get_member(s, c),
        )


_MEMBER_DECISION = entity.DatedDecision(
    anchor_column="enrolled_on",
    audit_action="v2gaggmember.status",
    before_code="v2gagg_confirmed_before_enrolment",
    by_column="confirmed_by",
    date_label="confirmed_on",
    decisive="active",
    entity="v2gagg_member",
    label="pool member",
    message="pool member {code} was enrolled by {actor};" " a second person must activate it",
    on_column="confirmed_on",
    table="v2gagg_members",
    transitions=MEMBER_TRANSITIONS,
)


def set_member_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MEMBER_STATUSES, "status")
    if target == "withdrawn":
        row = member_row(store, code)
        unpaid = store.fetch_one(
            "SELECT COUNT(*) AS n FROM v2gagg_allocations"
            " WHERE member_id = ?"
            " AND status IN ('pending','approved','held')",
            (row["id"],),
        )
        if unpaid is not None and int(unpaid["n"]):
            raise errors.ConflictError(
                f"pool member {code} still has unpaid allocations",
                code="v2gagg_member_allocations_open",
            )
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=member_row,
        get_one=get_member,
        code=code,
        target=target,
        on=on,
        decision=_MEMBER_DECISION,
    )
