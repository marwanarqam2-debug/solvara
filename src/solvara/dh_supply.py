"""Heat sources and thermal storage tanks.

Storage moves and peak shaves live in dh_storage, split at the
stored-heat movement seam and re-exported here.

Sources feed a network: waste heat, geothermal, biomass, heat
pumps, boilers and solar thermal. A source's supply temperature may
not exceed the network design supply, and its minimum stable output
is a share of its capacity. Storage tanks hold exact watt-hours;
stored heat only moves through a second-person confirmed charge or
discharge move, or a peak-shave execution, in the same transaction
as the status change — an overfill or underflow is refused whole,
never clamped to the tank bounds.

"""

from __future__ import annotations

from collections.abc import Callable

from solvara import district_heat as dh
from solvara import entity, errors, validate
from solvara.dh_storage import MOVE_KINDS as MOVE_KINDS
from solvara.dh_storage import MOVE_STATUSES as MOVE_STATUSES
from solvara.dh_storage import MOVE_TRANSITIONS as MOVE_TRANSITIONS
from solvara.dh_storage import PEAK_STATUSES as PEAK_STATUSES
from solvara.dh_storage import PEAK_TRANSITIONS as PEAK_TRANSITIONS
from solvara.dh_storage import TANK_SELECT as TANK_SELECT
from solvara.dh_storage import add_move as add_move
from solvara.dh_storage import add_peak as add_peak
from solvara.dh_storage import get_move as get_move
from solvara.dh_storage import get_peak as get_peak
from solvara.dh_storage import list_moves as list_moves
from solvara.dh_storage import list_peaks as list_peaks
from solvara.dh_storage import move_row as move_row
from solvara.dh_storage import peak_row as peak_row
from solvara.dh_storage import present_peak as present_peak
from solvara.dh_storage import require_active_tank as require_active_tank
from solvara.dh_storage import set_move_status as set_move_status
from solvara.dh_storage import set_peak_status as set_peak_status
from solvara.dh_storage import tank_row as tank_row
from solvara.render import Payload
from solvara.store import Row, Store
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
    TANK_SELECT,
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
