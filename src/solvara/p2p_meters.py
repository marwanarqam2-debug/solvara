"""Member meters for peer-to-peer trading communities.

Split from p2p_members at the meter seam: a meter carries a
direction and a watt capacity, at most one active meter may
cover a direction (bidirectional covers both), and a meter
backing open orders may not leave service. Re-exported from
p2p_members so existing imports are unchanged.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, p2p_members, validate
from solvara.entity_lifecycle import PLANNED_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.sqlident import in_list_sql
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import require_positive

METER_DIRECTIONS = ("import", "export", "bidirectional")
METER_STATUSES = entity.PLANNED_STATUSES
METER_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE


_METER_SELECT = (
    "SELECT p2p_member_meters.*, p2p_members.code AS member_code,"
    " p2p_members.status AS member_status,"
    " p2p_communities.code AS community_code FROM p2p_member_meters"
    " JOIN p2p_members ON p2p_members.id = p2p_member_meters.member_id"
    " JOIN p2p_communities ON p2p_communities.id = p2p_members.community_id"
)
_METER_SPEC: entity.Spec = (
    "code",
    ("member", "member_code"),
    ("community", "community_code"),
    "name",
    "direction",
    "capacity_w",
    entity.kw_field("capacity_kw", "capacity_w"),
    "status",
    "installed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
meter_row = entity.row_lookup(_METER_SELECT, "p2p_member_meters", "member meter")
get_meter = entity.presenter(meter_row, _METER_SPEC)
list_meters = entity.lister(
    "list_meters",
    _METER_SELECT,
    _METER_SPEC,
    "p2p_member_meters.code",
    (
        ("member_code", "p2p_members.code", validate.optional_code),
        ("community_code", "p2p_communities.code", validate.optional_code),
        ("status", "p2p_member_meters.status", validate.choice_filter(METER_STATUSES, "status")),
        (
            "direction",
            "p2p_member_meters.direction",
            validate.choice_filter(METER_DIRECTIONS, "direction"),
        ),
    ),
)


def covering_meter(store: Store, member_id: object, direction: str) -> Row | None:
    """Active meter covering ``direction`` (bidirectional covers both)."""
    return store.fetch_one(
        "SELECT * FROM p2p_member_meters WHERE member_id = ?"
        " AND status = 'active' AND direction IN (?, 'bidirectional')"
        " ORDER BY code LIMIT 1",
        (member_id, direction),
    )


def add_meter(
    store: Store,
    actor: str,
    *,
    code: str,
    member_code: str,
    name: str,
    direction: str,
    capacity_w: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    direction = validate.require_choice(direction, METER_DIRECTIONS, "direction")
    require_positive(capacity_w, "capacity")
    note = validate.optional_text(note, "note")
    with store.transaction():
        member = p2p_members.member_row(store, member_code)
        if member["status"] == "left":
            raise errors.ConflictError(
                f"community member {member_code} has left", code="member_left"
            )
        role = str(member["role"])
        if direction == "export" and role == "consumer":
            raise errors.ValidationError(
                "a consumer-only member cannot register an export meter",
                code="meter_role_mismatch",
            )
        if direction == "import" and role == "producer":
            raise errors.ValidationError(
                "a producer-only member cannot register an import meter",
                code="meter_role_mismatch",
            )
        return entity.create_row(
            store,
            actor,
            table="p2p_member_meters",
            label="member meter",
            values={
                "code": code,
                "member_id": member["id"],
                "name": name,
                "direction": direction,
                "capacity_w": capacity_w,
                "status": "planned",
                "installed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="p2pmeter.add",
            entity="p2p_member_meter",
            detail=f"{name} for {member_code}",
            lookup=meter_row,
            spec=_METER_SPEC,
        )


def _meter_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            if row["member_status"] != "active":
                raise errors.ConflictError(
                    f"community member {row['member_code']} is {row['member_status']};"
                    " meters activate only for active members",
                    code="member_not_active",
                )
            directions = (
                ("import", "export", "bidirectional")
                if row["direction"] == "bidirectional"
                else (str(row["direction"]), "bidirectional")
            )
            clash = store.fetch_one(
                in_list_sql(
                    "SELECT code FROM p2p_member_meters WHERE member_id = ?"
                    " AND status = 'active' AND direction",
                    len(directions),
                    " AND id != ? ORDER BY code LIMIT 1",
                ),
                (row["member_id"], *directions, row["id"]),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"member {row['member_code']} already has active meter"
                    f" {clash['code']} covering {row['direction']}",
                    code="meter_direction_covered",
                )
        if target in ("maintenance", "retired"):
            side = {"export": "sell", "import": "buy"}.get(str(row["direction"]))
            sides = (side,) if side else ("sell", "buy")
            found = store.fetch_one(
                in_list_sql(
                    "SELECT code FROM p2p_orders WHERE member_id = ?"
                    " AND status = 'open' AND side",
                    len(sides),
                    " ORDER BY code LIMIT 1",
                ),
                (row["member_id"], *sides),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"member meter {code} still backs open order {found['code']}",
                    code="meter_orders_open",
                )

    return guard


def set_meter_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, METER_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = meter_row(store, code)
        entity.check_transition("member meter", code, str(row["status"]), target, METER_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active" and row["installed_on"] is None:
            extra = {"installed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="p2p_member_meters",
            label="member meter",
            row=row,
            target=target,
            transitions=METER_TRANSITIONS,
            audit_action="p2pmeter.status",
            entity="p2p_member_meter",
            guard=lambda: _meter_guard(store, code, target)(row),
            extra=extra,
        )
        return get_meter(store, code)
