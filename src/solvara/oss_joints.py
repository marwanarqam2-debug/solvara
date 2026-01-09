"""Cable joints and repair splices along an export route.

Every joint is a future fault candidate, so each one is pinned
to its chainage along the route: factory joints made ashore,
field joints made on the lay vessel, transition joints at the
landing, and repair splices cut in after damage. Chainage must
fall on the route, water depth at the joint may not exceed
twice the substation depth (the route does not dive into a
trench the platform never saw), and no two live joints share
a chainage on one circuit. Joints move planned -> installed
-> tested, with failed, retirement and void; testing is
second-person and dated no earlier than installation, because
the crew that made a splice does not sign off its own work.
Chainage share of route is derived, never typed.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import oss_circuits as circuits
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative

JOINT_KINDS = ("factory", "field", "repair_splice", "transition")
JOINT_STATUSES = ("planned", "installed", "tested", "failed", "retired", "void")
JOINT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("installed", "void"),
    "installed": ("tested", "failed", "retired", "void"),
    "tested": ("failed", "retired"),
    "failed": ("retired",),
    "retired": (),
    "void": (),
}
MAX_DEPTH_MULTIPLE = 2

_SELECT = (
    "SELECT oss_joints.*, oss_circuits.code AS circuit_code,"
    " oss_circuits.status AS circuit_status,"
    " oss_circuits.route_milli_km AS circuit_route_milli_km,"
    " oss_substations.code AS substation_code,"
    " oss_substations.water_depth_milli_m AS substation_depth_milli_m,"
    " sites.code AS site_code FROM oss_joints"
    " JOIN oss_circuits ON oss_circuits.id = oss_joints.circuit_id"
    " JOIN oss_substations"
    " ON oss_substations.id = oss_circuits.substation_id"
    " JOIN sites ON sites.id = oss_substations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("circuit", "circuit_code"),
    ("substation", "substation_code"),
    ("site", "site_code"),
    "kind",
    "chainage_milli_km",
    entity.milli_field("chainage_km", "chainage_milli_km"),
    "water_depth_milli_m",
    entity.milli_field("water_depth_m", "water_depth_milli_m"),
    "installed_on",
    "status",
    "created_by",
    "tested_by",
    "tested_on",
    *entity.SPEC_TAIL,
)
joint_row = entity.row_lookup(_SELECT, "oss_joints", "cable joint", "oss_joint_not_found")


def present_joint(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["chainage_bp_of_route"] = ratio_bp(
        int(row["chainage_milli_km"]), int(row["circuit_route_milli_km"])
    )
    presented["remaining_milli_km"] = int(row["circuit_route_milli_km"]) - int(
        row["chainage_milli_km"]
    )
    presented["circuit_status"] = row["circuit_status"]
    return presented


get_joint = entity.derived_presenter(joint_row, present_joint)
list_joints = entity.presenting_lister(
    "list_joints",
    _SELECT,
    _SPEC,
    "oss_joints.chainage_milli_km, oss_joints.code",
    (
        ("circuit_code", "oss_circuits.code", validate.optional_code),
        ("kind", "oss_joints.kind", validate.choice_filter(JOINT_KINDS, "kind")),
        ("status", "oss_joints.status", validate.choice_filter(JOINT_STATUSES, "status")),
    ),
    get_joint,
)


def add_joint(
    store: Store,
    actor: str,
    *,
    code: str,
    circuit_code: str,
    kind: str,
    chainage_milli_km: int,
    water_depth_milli_m: int,
    installed_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, JOINT_KINDS, "kind")
    require_non_negative(chainage_milli_km, "chainage")
    require_non_negative(water_depth_milli_m, "water_depth")
    installed = parse_day(installed_on, "installed_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        circuit = circuits.require_live_circuit(store, circuit_code)
        if chainage_milli_km > int(circuit["route_milli_km"]):
            raise errors.ConflictError(
                f"chainage {chainage_milli_km} milli-km lies beyond"
                f" route {circuit['route_milli_km']} milli-km"
                f" on {circuit_code}",
                code="oss_joint_beyond_route",
            )
        substation = store.fetch_one(
            "SELECT water_depth_milli_m FROM oss_substations WHERE id = ?",
            (circuit["substation_id"],),
        )
        depth_cap = int(entity.require_written(substation)["water_depth_milli_m"])
        if water_depth_milli_m > depth_cap * MAX_DEPTH_MULTIPLE:
            raise errors.ConflictError(
                f"joint depth {water_depth_milli_m} milli-m exceeds"
                f" twice the substation depth {depth_cap} milli-m",
                code="oss_joint_too_deep",
            )
        clash = store.fetch_one(
            "SELECT code FROM oss_joints WHERE circuit_id = ?"
            " AND chainage_milli_km = ?"
            " AND status NOT IN ('void','retired')"
            " ORDER BY code LIMIT 1",
            (circuit["id"], chainage_milli_km),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"joint {clash['code']} already sits at chainage"
                f" {chainage_milli_km} milli-km on {circuit_code}",
                code="oss_joint_chainage_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="oss_joints",
            label="cable joint",
            values={
                "code": code,
                "circuit_id": circuit["id"],
                "kind": kind,
                "chainage_milli_km": chainage_milli_km,
                "water_depth_milli_m": water_depth_milli_m,
                "installed_on": installed,
                "status": "planned",
                "tested_by": None,
                "tested_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="ossjoint.add",
            entity="oss_joint",
            detail=f"{kind} at {chainage_milli_km} milli-km on {circuit_code}",
            present_row=lambda s, c: get_joint(s, c),
        )


_TESTED_DECISION = entity.DatedDecision(
    anchor_column="installed_on",
    audit_action="ossjoint.status",
    before_code="oss_joint_tested_before_installed",
    by_column="tested_by",
    date_label="tested_on",
    decisive="tested",
    entity="oss_joint",
    label="cable joint",
    message="cable joint {code} was recorded by {actor};" " a second person must test it",
    on_column="tested_on",
    table="oss_joints",
    transitions=JOINT_TRANSITIONS,
)
set_joint_status = dated_status_setter(
    JOINT_STATUSES, lookup=joint_row, get_one=get_joint, decision=_TESTED_DECISION
)
