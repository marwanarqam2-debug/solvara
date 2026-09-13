"""Thermal storage tanks and charge/discharge moves.

Split from ``dh_storage`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``dh_storage``, which
import surface.
"""

from __future__ import annotations  # noqa: I001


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
from solvara.entity_lifecycle import CONFIRMED_VOID_STATUSES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kwh, ratio_bp, require_positive

MOVE_KINDS = ("charge", "discharge")
MOVE_STATUSES = CONFIRMED_VOID_STATUSES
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
