"""Thermal storage tanks and charge/discharge moves.

Split from dh_supply at the storage seam: tanks hold exact
watt-hours, stored heat moves only through second-person confirmed
moves, and overfill or underflow is refused whole, never clamped.
Peak shaving lives in dh_peak, re-exported at the foot of this
module; the whole register is re-exported from dh_supply.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import district_heat as dh
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kwh, ratio_bp, require_positive

MOVE_KINDS = ("charge", "discharge")
MOVE_STATUSES = ("draft", "confirmed", "void")
MOVE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}


_TANK_SELECT = (
    "SELECT dh_storage_tanks.*, dh_networks.code AS network_code,"
    " dh_networks.status AS network_status FROM dh_storage_tanks"
    " JOIN dh_networks ON dh_networks.id = dh_storage_tanks.network_id"
)
_TANK_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    "name",
    "volume_milli_m3",
    entity.milli_field("volume_m3", "volume_milli_m3"),
    "capacity_wh",
    entity.kwh_field("capacity_kwh", "capacity_wh"),
    "stored_wh",
    entity.kwh_field("stored_kwh", "stored_wh"),
    "max_charge_w",
    entity.kw_field("max_charge_kw", "max_charge_w"),
    "max_discharge_w",
    entity.kw_field("max_discharge_kw", "max_discharge_w"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
tank_row = entity.row_lookup(_TANK_SELECT, "dh_storage_tanks", "storage tank")

require_active_tank = entity.status_guard(
    tank_row,
    "storage tank",
    forbidden={"retired": ("tank_retired", "is retired")},
    required=("active", "tank_not_active", "; stored heat moves need an active tank"),
)


def present_tank(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TANK_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dh_storage_moves WHERE tank_id = ?"
            "   AND status = 'draft') AS draft_moves,"
            " (SELECT COALESCE(SUM(energy_wh), 0) FROM dh_storage_moves"
            "   WHERE tank_id = ? AND status = 'confirmed'"
            "   AND kind = 'charge') AS charged_wh,"
            " (SELECT COALESCE(SUM(energy_wh), 0) FROM dh_storage_moves"
            "   WHERE tank_id = ? AND status = 'confirmed'"
            "   AND kind = 'discharge') AS discharged_wh,"
            " (SELECT COUNT(*) FROM dh_peak_shaves WHERE tank_id = ?"
            "   AND status IN ('planned','approved')) AS open_peak_shaves",
            (row["id"],) * 4,
        )
    )
    capacity = int(row["capacity_wh"])
    stored = int(row["stored_wh"])
    presented["fill_bp"] = ratio_bp(stored, capacity)
    presented["headroom_wh"] = capacity - stored
    presented["headroom_kwh"] = format_kwh(capacity - stored)
    presented["draft_moves"] = int(totals["draft_moves"])
    presented["charged_wh"] = int(totals["charged_wh"])
    presented["discharged_wh"] = int(totals["discharged_wh"])
    presented["open_peak_shaves"] = int(totals["open_peak_shaves"])
    return presented


get_tank = entity.derived_presenter(tank_row, present_tank)
list_tanks = entity.presenting_lister(
    "list_tanks",
    _TANK_SELECT,
    _TANK_SPEC,
    "dh_storage_tanks.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        (
            "status",
            "dh_storage_tanks.status",
            validate.choice_filter(dh.PLANNED_STATUSES, "status"),
        ),
    ),
    get_tank,
)


def add_tank(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    name: str,
    volume_milli_m3: int,
    capacity_wh: int,
    max_charge_w: int,
    max_discharge_w: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(volume_milli_m3, "volume")
    require_positive(capacity_wh, "capacity")
    require_positive(max_charge_w, "max_charge")
    require_positive(max_discharge_w, "max_discharge")
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = dh.require_live_network(store, network_code)
        if max_discharge_w > int(network["capacity_w"]):
            raise errors.ValidationError(
                f"max discharge {max_discharge_w} W exceeds network {network_code} capacity"
                f" {network['capacity_w']} W",
                code="discharge_exceeds_capacity",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_storage_tanks",
            label="storage tank",
            values={
                "code": code,
                "network_id": network["id"],
                "name": name,
                "volume_milli_m3": volume_milli_m3,
                "capacity_wh": capacity_wh,
                "stored_wh": 0,
                "max_charge_w": max_charge_w,
                "max_discharge_w": max_discharge_w,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="dhtank.add",
            entity="dh_storage_tank",
            detail=f"storage tank on {network_code}",
            present_row=lambda s, c: get_tank(s, c),
        )


def _tank_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "retired":
            if int(row["stored_wh"]) > 0:
                raise errors.ConflictError(
                    f"storage tank {code} still holds {row['stored_wh']} Wh",
                    code="tank_not_empty",
                )
            for sql, label, error in (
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
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"storage tank {code} still has {label} {found['code']}", code=error
                    )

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


from solvara.dh_peak import (  # noqa: E402
    PEAK_STATUSES as PEAK_STATUSES,
)
from solvara.dh_peak import (  # noqa: E402
    PEAK_TRANSITIONS as PEAK_TRANSITIONS,
)
from solvara.dh_peak import add_peak as add_peak  # noqa: E402
from solvara.dh_peak import get_peak as get_peak  # noqa: E402
from solvara.dh_peak import list_peaks as list_peaks  # noqa: E402
from solvara.dh_peak import peak_row as peak_row  # noqa: E402
from solvara.dh_peak import present_peak as present_peak  # noqa: E402
from solvara.dh_peak import set_peak_status as set_peak_status  # noqa: E402
