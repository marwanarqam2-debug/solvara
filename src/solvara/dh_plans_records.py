"""Maintenance isolations and seasonal demand plans.

Split from ``dh_plans`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``dh_plans``, which
import surface.
"""

from __future__ import annotations

from solvara import dh_substations, entity, errors, validate
from solvara import district_heat as dh
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day

ISOLATION_STATUSES = ("planned", "active", "completed", "cancelled")
ISOLATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
PLAN_STATUSES = ("draft", "approved", "locked")
PLAN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved",),
    "approved": ("locked",),
    "locked": (),
}

_ISOLATION_SELECT = (
    "SELECT dh_isolations.*, dh_networks.code AS network_code,"
    " dh_substations.code AS substation_code FROM dh_isolations"
    " JOIN dh_networks ON dh_networks.id = dh_isolations.network_id"
    " LEFT JOIN dh_substations ON dh_substations.id = dh_isolations.substation_id"
)
_ISOLATION_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    ("substation", "substation_code"),
    "reason",
    "starts_on",
    "ends_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
isolation_row = entity.row_lookup(_ISOLATION_SELECT, "dh_isolations", "heat isolation")


def present_isolation(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ISOLATION_SPEC)
    presented["scope"] = "substation" if row["substation_id"] is not None else "network"
    presented["duration_days"] = (
        parse_day(str(row["ends_on"]), "ends_on") - parse_day(str(row["starts_on"]), "starts_on")
    ).days
    return presented


get_isolation = entity.derived_presenter(isolation_row, present_isolation)
list_isolations = entity.presenting_lister(
    "list_isolations",
    _ISOLATION_SELECT,
    _ISOLATION_SPEC,
    "dh_isolations.starts_on, dh_isolations.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        ("substation_code", "dh_substations.code", validate.optional_code),
        (
            "status",
            "dh_isolations.status",
            validate.choice_filter(ISOLATION_STATUSES, "status"),
        ),
    ),
    get_isolation,
)


def add_isolation(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    substation_code: str | None = None,
    reason: str,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    reason = validate.require_name(reason, "reason")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise errors.ValidationError(
            f"ends_on {end} must follow starts_on {start}", code="bad_period"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = dh.require_live_network(store, network_code)
        substation_id: int | None = None
        if substation_code:
            substation = dh_substations.require_live_substation(store, substation_code)
            if int(substation["network_id"]) != int(network["id"]):
                raise errors.ValidationError(
                    f"substation {substation_code} does not belong to network {network_code}",
                    code="substation_network_mismatch",
                )
            substation_id = int(substation["id"])
        overlap = store.fetch_one(
            "SELECT code FROM dh_isolations WHERE network_id = ?"
            " AND status IN ('planned','active')"
            " AND starts_on < ? AND ? < ends_on"
            " AND (substation_id IS NULL OR ? IS NULL OR substation_id = ?)"
            " ORDER BY code LIMIT 1",
            (
                network["id"],
                end.isoformat(),
                start.isoformat(),
                substation_id,
                substation_id,
            ),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"open isolation {overlap['code']} already covers part of this scope" " and window",
                code="isolation_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="dh_isolations",
            label="heat isolation",
            values={
                "code": code,
                "network_id": network["id"],
                "substation_id": substation_id,
                "reason": reason,
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat(),
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="dhisolation.add",
            entity="dh_isolation",
            detail=f"isolation on {network_code}",
            present_row=lambda s, c: get_isolation(s, c),
        )
