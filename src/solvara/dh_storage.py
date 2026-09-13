"""Thermal storage tanks and charge/discharge moves.

Split from dh_supply at the storage seam: tanks hold exact
watt-hours, stored heat moves only through second-person confirmed
moves, and overfill or underflow is refused whole, never clamped.
Peak shaving lives in dh_peak, re-exported at the foot of this
module; the whole register is re-exported from dh_supply.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import district_heat as dh
from solvara import entity, errors, validate
from solvara.dh_peak import (
    PEAK_STATUSES as PEAK_STATUSES,
    PEAK_TRANSITIONS as PEAK_TRANSITIONS,
    add_peak as add_peak,
    get_peak as get_peak,
    list_peaks as list_peaks,
    peak_row as peak_row,
    present_peak as present_peak,
    set_peak_status as set_peak_status,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import require_positive

from solvara.dh_storage_records import (
    MOVE_KINDS as MOVE_KINDS,
    MOVE_STATUSES as MOVE_STATUSES,
    MOVE_TRANSITIONS as MOVE_TRANSITIONS,
    _TANK_SELECT as _TANK_SELECT,
    _TANK_SPEC as _TANK_SPEC,
    tank_row as tank_row,
    require_active_tank as require_active_tank,
    present_tank as present_tank,
    get_tank as get_tank,
    list_tanks as list_tanks,
    add_tank as add_tank,
)


def _tank_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "retired":
            if int(row["stored_wh"]) > 0:
                raise errors.ConflictError(
                    f"storage tank {code} still holds {row['stored_wh']} Wh",
                    code="tank_not_empty",
                )
            blockers = (
                (
                    "SELECT code FROM dh_storage_moves WHERE tank_id = ?"
                    " AND status = 'draft' ORDER BY code LIMIT 1",
                    "draft storage move",
                    "tank_moves_draft",
                ),
                (
                    "SELECT code FROM dh_peak_shaves WHERE tank_id = ?"
                    " AND status IN ('planned','approved') ORDER BY code LIMIT 1",
                    "open peak shave",
                    "tank_peak_shaves_open",
                ),
            )
            entity.require_no_blockers(store, row, "storage tank", blockers)

    return guard


set_tank_status = entity.status_setter(
    dh.PLANNED_STATUSES,
    table="dh_storage_tanks",
    label="storage tank",
    lookup=tank_row,
    transitions=dh.PLANNED_TRANSITIONS,
    audit_action="dhtank.status",
    entity="dh_storage_tank",
    get_one=get_tank,
    guard_factory=_tank_guard,
)

_MOVE_SELECT = (
    "SELECT dh_storage_moves.*, dh_storage_tanks.code AS tank_code,"
    " dh_networks.code AS network_code FROM dh_storage_moves"
    " JOIN dh_storage_tanks ON dh_storage_tanks.id = dh_storage_moves.tank_id"
    " JOIN dh_networks ON dh_networks.id = dh_storage_tanks.network_id"
)
_MOVE_SPEC: entity.Spec = (
    "code",
    ("tank", "tank_code"),
    ("network", "network_code"),
    "kind",
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "occurred_on",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
move_row = entity.row_lookup(_MOVE_SELECT, "dh_storage_moves", "storage move")
get_move = entity.presenter(move_row, _MOVE_SPEC)
list_moves = entity.lister(
    "list_moves",
    _MOVE_SELECT,
    _MOVE_SPEC,
    "dh_storage_moves.occurred_on, dh_storage_moves.code",
    (
        ("tank_code", "dh_storage_tanks.code", validate.optional_code),
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_storage_moves.status", validate.choice_filter(MOVE_STATUSES, "status")),
        ("kind", "dh_storage_moves.kind", validate.choice_filter(MOVE_KINDS, "kind")),
    ),
)


def add_move(
    store: Store,
    actor: str,
    *,
    code: str,
    tank_code: str,
    kind: str,
    energy_wh: int,
    occurred_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOVE_KINDS, "kind")
    require_positive(energy_wh, "energy")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        tank = require_active_tank(store, tank_code)
        # A full day at the rate cap is the most one dated move can
        # carry; anything larger is a recording error, not a clamp.
        rate = int(tank["max_charge_w"] if kind == "charge" else tank["max_discharge_w"])
        if energy_wh > rate * 24:
            raise errors.ValidationError(
                f"{kind} of {energy_wh} Wh exceeds a day at tank {tank_code} rate"
                f" {rate} W ({rate * 24} Wh)",
                code="move_exceeds_rate",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_storage_moves",
            label="storage move",
            values={
                "code": code,
                "tank_id": tank["id"],
                "kind": kind,
                "energy_wh": energy_wh,
                "occurred_on": day,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="dhtankmove.add",
            entity="dh_storage_move",
            detail=f"{kind} {energy_wh} Wh at {tank_code}",
            present_row=lambda s, c: get_move(s, c),
        )


def set_move_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, moves stored heat) / void."""
    target = validate.require_choice(status, MOVE_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = move_row(store, code)
        entity.check_transition("storage move", code, str(row["status"]), target, MOVE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"storage move {code} was recorded by {actor};" " a second person must confirm it",
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on {row['occurred_on']}",
                    code="confirmed_before_occurred",
                )
            tank = require_active_tank(store, str(row["tank_code"]))
            stored = int(tank["stored_wh"])
            energy = int(row["energy_wh"])
            if row["kind"] == "charge" and stored + energy > int(tank["capacity_wh"]):
                raise errors.ConflictError(
                    f"charge of {energy} Wh would overfill tank {row['tank_code']}"
                    f" ({stored} of {tank['capacity_wh']} Wh stored)",
                    code="tank_overfill",
                )
            if row["kind"] == "discharge" and energy > stored:
                raise errors.ConflictError(
                    f"discharge of {energy} Wh exceeds tank {row['tank_code']} stored"
                    f" {stored} Wh",
                    code="tank_underflow",
                )
            delta = energy if row["kind"] == "charge" else -energy
            store.execute(
                "UPDATE dh_storage_tanks SET stored_wh = stored_wh + ?,"
                " updated_at = updated_at WHERE id = ?",
                (delta, tank["id"]),
            )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dh_storage_moves",
            label="storage move",
            row=row,
            target=target,
            transitions=MOVE_TRANSITIONS,
            audit_action="dhtankmove.status",
            entity="dh_storage_move",
            extra=extra,
        )
        return get_move(store, code)
