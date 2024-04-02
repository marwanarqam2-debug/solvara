"""Heat sources feeding a district-heating network.

Waste heat, geothermal, biomass, heat pumps, boilers and solar
thermal. A source's supply temperature may not exceed the network
design supply, and its minimum stable output is a share of its
capacity. Thermal storage tanks, their charge/discharge moves and
peak shaving live in dh_storage, re-exported here so existing
imports are unchanged.
"""

from __future__ import annotations

from solvara import district_heat as dh
from solvara import entity, errors, validate
from solvara.dh_storage import MOVE_KINDS as MOVE_KINDS
from solvara.dh_storage import MOVE_STATUSES as MOVE_STATUSES
from solvara.dh_storage import MOVE_TRANSITIONS as MOVE_TRANSITIONS
from solvara.dh_storage import PEAK_STATUSES as PEAK_STATUSES
from solvara.dh_storage import PEAK_TRANSITIONS as PEAK_TRANSITIONS
from solvara.dh_storage import add_move as add_move
from solvara.dh_storage import add_peak as add_peak
from solvara.dh_storage import add_tank as add_tank
from solvara.dh_storage import get_move as get_move
from solvara.dh_storage import get_peak as get_peak
from solvara.dh_storage import get_tank as get_tank
from solvara.dh_storage import list_moves as list_moves
from solvara.dh_storage import list_peaks as list_peaks
from solvara.dh_storage import list_tanks as list_tanks
from solvara.dh_storage import move_row as move_row
from solvara.dh_storage import peak_row as peak_row
from solvara.dh_storage import present_peak as present_peak
from solvara.dh_storage import present_tank as present_tank
from solvara.dh_storage import require_active_tank as require_active_tank
from solvara.dh_storage import set_move_status as set_move_status
from solvara.dh_storage import set_peak_status as set_peak_status
from solvara.dh_storage import set_tank_status as set_tank_status
from solvara.dh_storage import tank_row as tank_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_bp, require_positive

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
