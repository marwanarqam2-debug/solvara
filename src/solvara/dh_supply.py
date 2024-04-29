"""Heat sources, thermal storage tanks and storage moves.

Sources feed a network: waste heat, geothermal, biomass, heat
pumps, boilers and solar thermal. A source's supply temperature may
not exceed the network design supply, and its minimum stable output
is a share of its capacity. Storage tanks hold exact watt-hours;
stored heat only moves through a second-person confirmed charge or
discharge move, or a peak-shave execution, in the same transaction
as the status change — an overfill or underflow is refused whole,
never clamped to the tank bounds.

Peak shaves live in ``dh_peak`` (re-exported here).
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import district_heat as dh
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kwh, ratio_bp, require_bp, require_positive

SOURCE_KINDS = (
    "waste_heat",
    "geothermal",
    "biomass",
    "heat_pump",
    "boiler",
    "solar_thermal",
    "electric_boiler",
)
MOVE_KINDS = ("charge", "discharge")
MOVE_STATUSES = ("draft", "confirmed", "void")
MOVE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}
_SOURCE_SELECT = (
    "SELECT dh_heat_sources.*, dh_networks.code AS network_code,"
    " dh_networks.design_supply_tenths_c AS design_supply_tenths_c,"
    " dh_networks.capacity_w AS network_capacity_w FROM dh_heat_sources"
    " JOIN dh_networks ON dh_networks.id = dh_heat_sources.network_id"
)
_SOURCE_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    "name",
    "kind",
    "capacity_w",
    entity.kw_field("capacity_kw", "capacity_w"),
    "supply_tenths_c",
    entity.tenths_field("supply_c", "supply_tenths_c"),
    "min_output_bp",
    entity.bp_field("min_output_percent", "min_output_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
source_row = entity.row_lookup(_SOURCE_SELECT, "dh_heat_sources", "heat source")


def present_source(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SOURCE_SPEC)
    presented["min_output_w"] = int(row["capacity_w"]) * int(row["min_output_bp"]) // 10_000
    presented["share_of_network_bp"] = ratio_bp(
        int(row["capacity_w"]), int(row["network_capacity_w"])
    )
    presented["supply_shortfall_tenths_c"] = max(
        0, int(row["design_supply_tenths_c"]) - int(row["supply_tenths_c"])
    )
    presented["meets_design_supply"] = int(row["supply_tenths_c"]) >= int(
        row["design_supply_tenths_c"]
    )
    return presented


get_source = entity.derived_presenter(source_row, present_source)
list_sources = entity.presenting_lister(
    "list_sources",
    _SOURCE_SELECT,
    _SOURCE_SPEC,
    "dh_heat_sources.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_heat_sources.status", validate.choice_filter(dh.PLANNED_STATUSES, "status")),
        ("kind", "dh_heat_sources.kind", validate.choice_filter(SOURCE_KINDS, "kind")),
    ),
    get_source,
)


def add_source(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    name: str,
    kind: str,
    capacity_w: int,
    supply_tenths_c: int,
    min_output_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, SOURCE_KINDS, "kind")
    require_positive(capacity_w, "capacity")
    if not 200 <= supply_tenths_c <= 2000:
        raise errors.ValidationError(
            "supply_temp must be between 20 and 200 C", code="temp_out_of_range"
        )
    require_bp(min_output_bp, "min_output")
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = dh.require_live_network(store, network_code)
        if supply_tenths_c > int(network["design_supply_tenths_c"]):
            raise errors.ValidationError(
                f"supply {supply_tenths_c / 10:g} C exceeds network {network_code} design"
                f" supply {int(network['design_supply_tenths_c']) / 10:g} C",
                code="temp_outside_design",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_heat_sources",
            label="heat source",
            values={
                "code": code,
                "network_id": network["id"],
                "name": name,
                "kind": kind,
                "capacity_w": capacity_w,
                "supply_tenths_c": supply_tenths_c,
                "min_output_bp": min_output_bp,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="dhsource.add",
            entity="dh_heat_source",
            detail=f"{kind} source on {network_code}",
            present_row=lambda s, c: get_source(s, c),
        )


set_source_status = entity.status_setter(
    dh.PLANNED_STATUSES,
    table="dh_heat_sources",
    label="heat source",
    lookup=source_row,
    transitions=dh.PLANNED_TRANSITIONS,
    audit_action="dhsource.status",
    entity="dh_heat_source",
    get_one=get_source,
)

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
    PEAK_STATUSES,
    PEAK_TRANSITIONS,
    add_peak,
    get_peak,
    list_peaks,
    peak_row,
    present_peak,
    set_peak_status,
)

__all__ = [
    "PEAK_STATUSES",
    "PEAK_TRANSITIONS",
    "add_peak",
    "get_peak",
    "list_peaks",
    "peak_row",
    "present_peak",
    "set_peak_status",
]
