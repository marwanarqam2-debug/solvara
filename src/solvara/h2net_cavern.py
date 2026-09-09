"""Salt caverns and their injection/withdrawal ledger.

A cavern carries working capacity above an unusable cushion, daily
injection and withdrawal rate caps, and a pressure window every
move is judged against. Inventory is derived, never stored as a
counter: confirmed/locked injections minus confirmed/locked
withdrawals minus leakage estimates, so the ledger and the
headline can never disagree. Moves confirm second-person only
while the cavern is active, the day's confirmed total of that kind
plus this move fits the rate cap, pressure sits inside the window,
and inventory stays between cushion and total capacity; every
bound is refused whole, never clamped.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_positive

from solvara.h2net_cavern_records import (
    CAVERN_STATUSES as CAVERN_STATUSES,
    CAVERN_TRANSITIONS as CAVERN_TRANSITIONS,
    MOVE_KINDS as MOVE_KINDS,
    MOVE_STATUSES as MOVE_STATUSES,
    MOVE_TRANSITIONS as MOVE_TRANSITIONS,
    inventory_grams as inventory_grams,
    _CAVERN_SELECT as _CAVERN_SELECT,
    _CAVERN_SPEC as _CAVERN_SPEC,
    cavern_row as cavern_row,
    require_live_cavern as require_live_cavern,
    require_active_cavern as require_active_cavern,
    present_cavern as present_cavern,
    get_cavern as get_cavern,
    list_caverns as list_caverns,
    add_cavern as add_cavern,
)


def set_cavern_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CAVERN_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = cavern_row(store, code)
        entity.check_transition("salt cavern", code, str(row["status"]), target, CAVERN_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            sites.check_site_open(row["site_status"], row["site_code"])
            if row["pipeline_status"] == "retired":
                raise errors.ConflictError(
                    f"hydrogen pipeline {row['pipeline_code']} is retired",
                    code="pipeline_retired",
                )
            if row["commissioned_on"] is None:
                extra = {"commissioned_on": day}
        if target == "retired":
            blockers = (
                (
                    "SELECT code FROM h2n_cavern_moves WHERE cavern_id = ?"
                    " AND status = 'draft' ORDER BY code LIMIT 1",
                    "draft move",
                    "cavern_moves_draft",
                ),
                (
                    "SELECT code FROM h2n_leaks WHERE cavern_id = ?"
                    " AND status != 'closed' ORDER BY code LIMIT 1",
                    "open leak",
                    "cavern_leaks_open",
                ),
            )
            entity.require_no_blockers(store, row, "salt cavern", blockers)
            inventory = inventory_grams(store, row["id"])
            if inventory > int(row["cushion_grams"]):
                raise errors.ConflictError(
                    f"salt cavern {code} still holds {inventory} g above its"
                    f" {row['cushion_grams']} g cushion",
                    code="cavern_inventory_remaining",
                )
        entity.apply_status_change(
            store,
            actor,
            table="h2n_caverns",
            label="salt cavern",
            row=row,
            target=target,
            transitions=CAVERN_TRANSITIONS,
            audit_action="h2cavern.status",
            entity="h2n_cavern",
            extra=extra,
        )
        return get_cavern(store, code)


_MOVE_SELECT = (
    "SELECT h2n_cavern_moves.*, h2n_caverns.code AS cavern_code"
    " FROM h2n_cavern_moves"
    " JOIN h2n_caverns ON h2n_caverns.id = h2n_cavern_moves.cavern_id"
)
_MOVE_SPEC: entity.Spec = (
    "code",
    ("cavern", "cavern_code"),
    "kind",
    "quantity_grams",
    entity.kg_field("quantity_kg", "quantity_grams"),
    "occurred_on",
    "pressure_milli_bar",
    entity.milli_field("pressure_bar", "pressure_milli_bar"),
    *entity.CONFIRMED_SPEC_TAIL,
)
move_row = entity.row_lookup(_MOVE_SELECT, "h2n_cavern_moves", "cavern move")
get_move = entity.presenter(move_row, _MOVE_SPEC)
list_moves = entity.lister(
    "list_moves",
    _MOVE_SELECT,
    _MOVE_SPEC,
    "h2n_cavern_moves.occurred_on, h2n_cavern_moves.code",
    (
        ("cavern_code", "h2n_caverns.code", validate.optional_code),
        ("status", "h2n_cavern_moves.status", validate.choice_filter(MOVE_STATUSES, "status")),
        ("kind", "h2n_cavern_moves.kind", validate.choice_filter(MOVE_KINDS, "kind")),
    ),
)


def _check_move(
    store: Store,
    cavern: Row,
    kind: str,
    quantity_grams: int,
    pressure_milli_bar: int,
    day: str,
    *,
    exclude_code: str | None = None,
) -> None:
    """Rate, pressure and inventory guards for one cavern move."""
    if (
        not int(cavern["min_pressure_milli_bar"])
        <= pressure_milli_bar
        <= int(cavern["max_pressure_milli_bar"])
    ):
        raise errors.ValidationError(
            f"pressure {pressure_milli_bar} milli-bar is outside cavern"
            f" {cavern['code']} window {cavern['min_pressure_milli_bar']}-"
            f"{cavern['max_pressure_milli_bar']} milli-bar",
            code="move_pressure_outside_window",
        )
    cap_column = (
        "max_injection_grams_per_day" if kind == "injection" else "max_withdrawal_grams_per_day"
    )
    same_day = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(quantity_grams), 0) AS total"
            " FROM h2n_cavern_moves WHERE cavern_id = ? AND kind = ?"
            " AND occurred_on = ? AND status IN ('confirmed','locked')"
            " AND code != ?",
            (cavern["id"], kind, day, exclude_code or ""),
        )
    )
    if int(same_day["total"]) + quantity_grams > int(cavern[cap_column]):
        raise errors.ValidationError(
            f"{kind} of {quantity_grams} g on {day} would take cavern"
            f" {cavern['code']} to {int(same_day['total']) + quantity_grams} g,"
            f" above its {cavern[cap_column]} g/day cap",
            code="move_exceeds_rate_cap",
        )
    inventory = inventory_grams(store, cavern["id"])
    if kind == "injection":
        total_capacity = int(cavern["working_capacity_grams"]) + int(cavern["cushion_grams"])
        if inventory + quantity_grams > total_capacity:
            raise errors.ConflictError(
                f"injection of {quantity_grams} g would exceed cavern"
                f" {cavern['code']} capacity ({inventory} of {total_capacity} g held)",
                code="cavern_capacity_exceeded",
            )
    elif inventory - quantity_grams < int(cavern["cushion_grams"]):
        raise errors.ConflictError(
            f"withdrawal of {quantity_grams} g would take cavern {cavern['code']}"
            f" to {inventory - quantity_grams} g, below its"
            f" {cavern['cushion_grams']} g cushion",
            code="withdrawal_below_cushion",
        )


def add_move(
    store: Store,
    actor: str,
    *,
    code: str,
    cavern_code: str,
    kind: str,
    quantity_grams: int,
    occurred_on: str,
    pressure_milli_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOVE_KINDS, "kind")
    require_positive(quantity_grams, "quantity")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    require_positive(pressure_milli_bar, "pressure")
    note = validate.optional_text(note, "note")
    with store.transaction():
        cavern = require_active_cavern(store, cavern_code)
        _check_move(store, cavern, kind, quantity_grams, pressure_milli_bar, day)
        return entity.create_row(
            store,
            actor,
            table="h2n_cavern_moves",
            label="cavern move",
            values={
                "code": code,
                "cavern_id": cavern["id"],
                "kind": kind,
                "quantity_grams": quantity_grams,
                "occurred_on": day,
                "pressure_milli_bar": pressure_milli_bar,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="h2cavernmove.add",
            entity="h2n_cavern_move",
            detail=f"{kind} {quantity_grams} g at {cavern_code} on {day}",
            present_row=lambda s, c: get_move(s, c),
        )


def set_move_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, re-checked) -> locked."""
    target = validate.require_choice(status, MOVE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = move_row(store, code)
        entity.check_transition("cavern move", code, str(row["status"]), target, MOVE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"cavern move {code} was recorded by {actor};" " a second person must confirm it",
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on {row['occurred_on']}",
                    code="confirmed_before_occurred",
                )
            cavern = require_active_cavern(store, str(row["cavern_code"]))
            _check_move(
                store,
                cavern,
                str(row["kind"]),
                int(row["quantity_grams"]),
                int(row["pressure_milli_bar"]),
                str(row["occurred_on"]),
                exclude_code=code,
            )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="h2n_cavern_moves",
            label="cavern move",
            row=row,
            target=target,
            transitions=MOVE_TRANSITIONS,
            audit_action="h2cavernmove.status",
            entity="h2n_cavern_move",
            extra=extra,
        )
        return get_move(store, code)
