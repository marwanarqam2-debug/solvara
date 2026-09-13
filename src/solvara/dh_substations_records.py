"""District heating substations and heat exchangers.

Split from ``dh_substations`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``dh_substations``, which
import surface.
"""

from __future__ import annotations

from solvara import district_heat as dh
from solvara import entity, errors, validate
from solvara.district_heat import PLANNED_STATUSES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_positive

SUBSTATION_KINDS = ("customer", "booster", "pumping")
EXCHANGER_KINDS = ("plate", "shell_tube", "brazed_plate")

_SUBSTATION_SELECT = (
    "SELECT dh_substations.*, dh_networks.code AS network_code,"
    " dh_networks.status AS network_status,"
    " dh_networks.capacity_w AS network_capacity_w FROM dh_substations"
    " JOIN dh_networks ON dh_networks.id = dh_substations.network_id"
)
_SUBSTATION_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    "name",
    "kind",
    "contracted_w",
    entity.kw_field("contracted_kw", "contracted_w"),
    "design_supply_tenths_c",
    entity.tenths_field("design_supply_c", "design_supply_tenths_c"),
    "design_return_tenths_c",
    entity.tenths_field("design_return_c", "design_return_tenths_c"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
substation_row = entity.row_lookup(_SUBSTATION_SELECT, "dh_substations", "heat substation")

require_live_substation = entity.status_guard(
    substation_row,
    "heat substation",
    forbidden={"retired": ("substation_retired", "is retired")},
)
require_active_substation = entity.status_guard(
    substation_row,
    "heat substation",
    forbidden={"retired": ("substation_retired", "is retired")},
    required=(
        "active",
        "substation_not_active",
        "; heat delivery needs an active substation",
    ),
)


def present_substation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SUBSTATION_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dh_exchangers WHERE substation_id = ?"
            "   AND status = 'active') AS exchangers,"
            " (SELECT COALESCE(SUM(rated_w), 0) FROM dh_exchangers"
            "   WHERE substation_id = ? AND status = 'active') AS exchanger_w,"
            " (SELECT COUNT(*) FROM dh_heat_meters WHERE substation_id = ?"
            "   AND status != 'retired') AS meters,"
            " (SELECT COUNT(*) FROM dh_isolations"
            "   WHERE (substation_id = ? OR (substation_id IS NULL"
            "     AND network_id = ?)) AND status = 'active') AS isolations",
            (row["id"], row["id"], row["id"], row["id"], row["network_id"]),
        )
    )
    presented["active_exchangers"] = int(totals["exchangers"])
    presented["exchanger_rated_w"] = int(totals["exchanger_w"])
    presented["exchanger_cover_bp"] = ratio_bp(int(totals["exchanger_w"]), int(row["contracted_w"]))
    presented["meter_count"] = int(totals["meters"])
    presented["active_isolations"] = int(totals["isolations"])
    presented["isolated"] = int(totals["isolations"]) > 0
    return presented


get_substation = entity.derived_presenter(substation_row, present_substation)
list_substations = entity.presenting_lister(
    "list_substations",
    _SUBSTATION_SELECT,
    _SUBSTATION_SPEC,
    "dh_substations.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_substations.status", validate.choice_filter(PLANNED_STATUSES, "status")),
        ("kind", "dh_substations.kind", validate.choice_filter(SUBSTATION_KINDS, "kind")),
    ),
    get_substation,
)


def add_substation(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    name: str,
    kind: str,
    contracted_w: int,
    design_supply_tenths_c: int,
    design_return_tenths_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, SUBSTATION_KINDS, "kind")
    require_positive(contracted_w, "contracted")
    dh.require_temps(design_supply_tenths_c, design_return_tenths_c, 50)
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = dh.require_live_network(store, network_code)
        dh.require_within_design(network, design_supply_tenths_c, design_return_tenths_c)
        if contracted_w > int(network["capacity_w"]):
            raise errors.ValidationError(
                f"contracted {contracted_w} W exceeds network {network_code} capacity"
                f" {network['capacity_w']} W",
                code="contracted_exceeds_capacity",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_substations",
            label="heat substation",
            values={
                "code": code,
                "network_id": network["id"],
                "name": name,
                "kind": kind,
                "contracted_w": contracted_w,
                "design_supply_tenths_c": design_supply_tenths_c,
                "design_return_tenths_c": design_return_tenths_c,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="dhsubstation.add",
            entity="dh_substation",
            detail=f"{kind} substation on {network_code}",
            present_row=lambda s, c: get_substation(s, c),
        )
