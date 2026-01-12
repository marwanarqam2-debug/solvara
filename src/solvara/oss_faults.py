"""Export cable faults: capacity taken away, then won back.

A fault pins the damage to a chainage on one circuit --
insulation, phase, earth, sheath, armour, joint failure or
third-party damage -- with the export capacity it took away,
never more than the circuit rating it struck. Faults move
open -> investigating -> repaired -> closed, with void for
false alarms. Marking repaired is second-person, dated no
earlier than the fault, and needs a tested repair splice on
the circuit installed no earlier than the fault: a cable is
not repaired by declaration, it is repaired by a splice that
passed its test. Lost-capacity share and chainage share are
derived, never typed.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import oss_circuits as circuits
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative

FAULT_KINDS = (
    "insulation",
    "phase",
    "earth",
    "sheath",
    "armour",
    "joint_failure",
    "third_party",
)
FAULT_STATUSES = ("open", "investigating", "repaired", "closed", "void")
FAULT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("investigating", "void"),
    "investigating": ("repaired", "void"),
    "repaired": ("closed",),
    "closed": (),
    "void": (),
}

_SELECT = (
    "SELECT oss_faults.*, oss_circuits.code AS circuit_code,"
    " oss_circuits.status AS circuit_status,"
    " oss_circuits.route_milli_km AS circuit_route_milli_km,"
    " oss_circuits.rated_milli_mva AS circuit_rated_milli_mva,"
    " oss_substations.code AS substation_code,"
    " sites.code AS site_code FROM oss_faults"
    " JOIN oss_circuits ON oss_circuits.id = oss_faults.circuit_id"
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
    "occurred_on",
    "chainage_milli_km",
    entity.milli_field("chainage_km", "chainage_milli_km"),
    "lost_milli_mva",
    entity.milli_field("lost_mva", "lost_milli_mva"),
    "status",
    "created_by",
    "repaired_by",
    "repaired_on",
    *entity.SPEC_TAIL,
)
fault_row = entity.row_lookup(_SELECT, "oss_faults", "cable fault", "oss_fault_not_found")


def present_fault(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["chainage_bp_of_route"] = ratio_bp(
        int(row["chainage_milli_km"]), int(row["circuit_route_milli_km"])
    )
    presented["lost_bp_of_circuit"] = ratio_bp(
        int(row["lost_milli_mva"]), int(row["circuit_rated_milli_mva"])
    )
    presented["circuit_status"] = row["circuit_status"]
    return presented


get_fault = entity.derived_presenter(fault_row, present_fault)
list_faults = entity.presenting_lister(
    "list_faults",
    _SELECT,
    _SPEC,
    "oss_faults.occurred_on, oss_faults.code",
    (
        ("circuit_code", "oss_circuits.code", validate.optional_code),
        ("kind", "oss_faults.kind", validate.choice_filter(FAULT_KINDS, "kind")),
        ("status", "oss_faults.status", validate.choice_filter(FAULT_STATUSES, "status")),
    ),
    get_fault,
)


def add_fault(
    store: Store,
    actor: str,
    *,
    code: str,
    circuit_code: str,
    kind: str,
    occurred_on: str,
    chainage_milli_km: int,
    lost_milli_mva: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, FAULT_KINDS, "kind")
    require_non_negative(chainage_milli_km, "chainage")
    require_non_negative(lost_milli_mva, "lost")
    occurred = parse_day(occurred_on, "occurred_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        circuit = circuits.require_live_circuit(store, circuit_code)
        if chainage_milli_km > int(circuit["route_milli_km"]):
            raise errors.ConflictError(
                f"chainage {chainage_milli_km} milli-km lies beyond"
                f" route {circuit['route_milli_km']} milli-km"
                f" on {circuit_code}",
                code="oss_fault_beyond_route",
            )
        if lost_milli_mva > int(circuit["rated_milli_mva"]):
            raise errors.ConflictError(
                f"lost capacity {lost_milli_mva} milli-MVA exceeds"
                f" circuit rating {circuit['rated_milli_mva']}"
                f" milli-MVA on {circuit_code}",
                code="oss_fault_lost_above_rating",
            )
        return entity.create_row(
            store,
            actor,
            table="oss_faults",
            label="cable fault",
            values={
                "code": code,
                "circuit_id": circuit["id"],
                "kind": kind,
                "occurred_on": occurred,
                "chainage_milli_km": chainage_milli_km,
                "lost_milli_mva": lost_milli_mva,
                "status": "open",
                "repaired_by": None,
                "repaired_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="ossfault.add",
            entity="oss_fault",
            detail=f"{kind} at {chainage_milli_km} milli-km on {circuit_code}",
            present_row=lambda s, c: get_fault(s, c),
        )


def set_fault_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, FAULT_STATUSES, "status")
    day = day_or_today(on, "repaired_on")
    with store.transaction():
        row = fault_row(store, code)
        entity.check_transition("cable fault", code, str(row["status"]), target, FAULT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "repaired":
            entity.second_person(
                row, "created_by", actor, "cable fault", code, "recorded", "mark it repaired"
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"repaired_on {day} precedes occurred_on {row['occurred_on']}",
                    code="oss_fault_repaired_before_occurred",
                )
            splice = store.fetch_one(
                "SELECT code FROM oss_joints WHERE circuit_id = ?"
                " AND kind = 'repair_splice' AND status = 'tested'"
                " AND installed_on >= ? ORDER BY code LIMIT 1",
                (row["circuit_id"], row["occurred_on"]),
            )
            if splice is None:
                raise errors.ConflictError(
                    f"cable fault {code} has no tested repair splice"
                    f" on {row['circuit_code']} since {row['occurred_on']}",
                    code="oss_fault_no_repair_splice",
                )
            extra = {"repaired_by": actor, "repaired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="oss_faults",
            label="cable fault",
            row=row,
            target=target,
            transitions=FAULT_TRANSITIONS,
            audit_action="ossfault.status",
            entity="oss_fault",
            extra=extra,
        )
        return get_fault(store, code)
