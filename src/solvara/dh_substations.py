"""District heating substations and heat exchangers.

Split from district_heat.py at the customer-connection seam:
networks stay there; substations contract capacity against a
network (active contracts may never sum beyond network capacity,
design temperatures inside the network regime) and exchangers hang
off a substation (active ratings may never sum beyond the
substation contract, so a customer cannot draw more than they
contracted through extra iron).
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.district_heat import PLANNED_STATUSES, PLANNED_TRANSITIONS
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_positive

from solvara.dh_substations_records import (
    SUBSTATION_KINDS as SUBSTATION_KINDS,
    EXCHANGER_KINDS as EXCHANGER_KINDS,
    _SUBSTATION_SELECT as _SUBSTATION_SELECT,
    _SUBSTATION_SPEC as _SUBSTATION_SPEC,
    substation_row as substation_row,
    require_live_substation as require_live_substation,
    require_active_substation as require_active_substation,
    present_substation as present_substation,
    get_substation as get_substation,
    list_substations as list_substations,
    add_substation as add_substation,
)


def _substation_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            if row["network_status"] != "active":
                raise errors.ConflictError(
                    f"heat network {row['network_code']} is {row['network_status']};"
                    " substation activation needs an active network",
                    code="network_not_active",
                )
            total = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(contracted_w), 0) AS w FROM dh_substations"
                    " WHERE network_id = ? AND status = 'active' AND id != ?",
                    (row["network_id"], row["id"]),
                )
            )["w"]
            if int(total) + int(row["contracted_w"]) > int(row["network_capacity_w"]):
                raise errors.ConflictError(
                    f"active contracts would reach {int(total) + int(row['contracted_w'])} W,"
                    f" beyond network {row['network_code']} capacity"
                    f" {row['network_capacity_w']} W",
                    code="contracted_exceeds_capacity",
                )
            isolated = store.fetch_one(
                "SELECT code FROM dh_isolations WHERE status = 'active'"
                " AND (substation_id = ? OR (substation_id IS NULL AND network_id = ?))"
                " ORDER BY code LIMIT 1",
                (row["id"], row["network_id"]),
            )
            if isolated is not None:
                raise errors.ConflictError(
                    f"heat substation {code} is under active isolation {isolated['code']}",
                    code="substation_isolated",
                )
        if target == "retired":
            blockers = (
                (
                    "SELECT code FROM dh_exchangers WHERE substation_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live heat exchanger",
                    "substation_exchangers_live",
                ),
                (
                    "SELECT code FROM dh_heat_meters WHERE substation_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live heat meter",
                    "substation_meters_live",
                ),
            )
            entity.require_no_blockers(store, row, "heat substation", blockers)

    return guard


set_substation_status = entity.status_setter(
    PLANNED_STATUSES,
    table="dh_substations",
    label="heat substation",
    lookup=substation_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="dhsubstation.status",
    entity="dh_substation",
    get_one=get_substation,
    guard_factory=_substation_guard,
)

_EXCHANGER_SELECT = (
    "SELECT dh_exchangers.*, dh_substations.code AS substation_code,"
    " dh_substations.contracted_w AS contracted_w,"
    " dh_networks.code AS network_code FROM dh_exchangers"
    " JOIN dh_substations ON dh_substations.id = dh_exchangers.substation_id"
    " JOIN dh_networks ON dh_networks.id = dh_substations.network_id"
)
_EXCHANGER_SPEC: entity.Spec = (
    "code",
    ("substation", "substation_code"),
    ("network", "network_code"),
    "kind",
    "rated_w",
    entity.kw_field("rated_kw", "rated_w"),
    "approach_tenths_c",
    entity.tenths_field("approach_c", "approach_tenths_c"),
    "efficiency_bp",
    entity.bp_field("efficiency_percent", "efficiency_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
exchanger_row = entity.row_lookup(_EXCHANGER_SELECT, "dh_exchangers", "heat exchanger")
get_exchanger = entity.presenter(exchanger_row, _EXCHANGER_SPEC)
list_exchangers = entity.lister(
    "list_exchangers",
    _EXCHANGER_SELECT,
    _EXCHANGER_SPEC,
    "dh_exchangers.code",
    (
        ("substation_code", "dh_substations.code", validate.optional_code),
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_exchangers.status", validate.choice_filter(PLANNED_STATUSES, "status")),
        ("kind", "dh_exchangers.kind", validate.choice_filter(EXCHANGER_KINDS, "kind")),
    ),
)


def add_exchanger(
    store: Store,
    actor: str,
    *,
    code: str,
    substation_code: str,
    kind: str,
    rated_w: int,
    approach_tenths_c: int,
    efficiency_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, EXCHANGER_KINDS, "kind")
    require_positive(rated_w, "rated")
    if not 1 <= approach_tenths_c <= 500:
        raise errors.ValidationError(
            "approach must be between 0.1 and 50 C", code="approach_out_of_range"
        )
    if not 5000 <= efficiency_bp <= 10000:
        raise errors.ValidationError(
            "efficiency must be between 50% and 100%", code="efficiency_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        substation = require_live_substation(store, substation_code)
        if rated_w > int(substation["contracted_w"]):
            raise errors.ValidationError(
                f"rated {rated_w} W exceeds substation {substation_code} contract"
                f" {substation['contracted_w']} W",
                code="exchanger_exceeds_contract",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_exchangers",
            label="heat exchanger",
            values={
                "code": code,
                "substation_id": substation["id"],
                "kind": kind,
                "rated_w": rated_w,
                "approach_tenths_c": approach_tenths_c,
                "efficiency_bp": efficiency_bp,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="dhexchanger.add",
            entity="dh_exchanger",
            detail=f"{kind} exchanger at {substation_code}",
            present_row=lambda s, c: get_exchanger(s, c),
        )


def _exchanger_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            total = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(rated_w), 0) AS w FROM dh_exchangers"
                    " WHERE substation_id = ? AND status = 'active' AND id != ?",
                    (row["substation_id"], row["id"]),
                )
            )["w"]
            if int(total) + int(row["rated_w"]) > int(row["contracted_w"]):
                raise errors.ConflictError(
                    f"active exchangers would reach {int(total) + int(row['rated_w'])} W,"
                    f" beyond substation {row['substation_code']} contract"
                    f" {row['contracted_w']} W",
                    code="exchanger_exceeds_contract",
                )

    return guard


set_exchanger_status = entity.status_setter(
    PLANNED_STATUSES,
    table="dh_exchangers",
    label="heat exchanger",
    lookup=exchanger_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="dhexchanger.status",
    entity="dh_exchanger",
    get_one=get_exchanger,
    guard_factory=_exchanger_guard,
)
