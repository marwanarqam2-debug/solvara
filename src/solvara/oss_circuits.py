"""Subsea export cable circuits: one route ashore.

Each row is one circuit -- export or interconnector -- stated by
route length, voltage, conductor cross-section, continuous
current rating, apparent-power rating and burial target. The
route may not be shorter than the substation's distance to
shore (a cable cannot beat the straight line) nor beyond three
times it (no route detours that far), voltage must match the
substation export voltage it lands from, the live circuits may
not outgrow the planned count, and no two live circuits share
a landing reference. Circuits move planned -> installed ->
energised, with maintenance, retirement and void; energising
is second-person and dated, and a circuit with an open fault
or unverified survey may not retire until both are decided.
Route slack, rating share and child counts are derived.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import oss_substations as substations
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_positive

CIRCUIT_KINDS = ("export", "interconnector")
CIRCUIT_STATUSES = ("planned", "installed", "energised", "maintenance", "retired", "void")
CIRCUIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("installed", "void"),
    "installed": ("energised", "retired", "void"),
    "energised": ("maintenance", "retired"),
    "maintenance": ("energised", "retired"),
    "retired": (),
    "void": (),
}
MAX_ROUTE_MULTIPLE = 3
MIN_BURIAL_TARGET_MILLI_M = 500
MAX_BURIAL_TARGET_MILLI_M = 5_000

_SELECT = (
    "SELECT oss_circuits.*, oss_substations.code AS substation_code,"
    " oss_substations.status AS substation_status,"
    " oss_substations.distance_milli_km AS substation_distance_milli_km,"
    " oss_substations.rated_milli_mva AS substation_rated_milli_mva,"
    " sites.code AS site_code FROM oss_circuits"
    " JOIN oss_substations"
    " ON oss_substations.id = oss_circuits.substation_id"
    " JOIN sites ON sites.id = oss_substations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("substation", "substation_code"),
    ("site", "site_code"),
    "kind",
    "route_milli_km",
    entity.milli_field("route_km", "route_milli_km"),
    "voltage_milli_kv",
    entity.milli_field("voltage_kv", "voltage_milli_kv"),
    "conductor_milli_mm2",
    entity.milli_field("conductor_mm2", "conductor_milli_mm2"),
    "continuous_milli_a",
    entity.milli_field("continuous_a", "continuous_milli_a"),
    "rated_milli_mva",
    entity.milli_field("rated_mva", "rated_milli_mva"),
    "burial_target_milli_m",
    entity.milli_field("burial_target_m", "burial_target_milli_m"),
    "landing_ref",
    "status",
    "created_by",
    "commissioned_by",
    "commissioned_on",
    *entity.SPEC_TAIL,
)
circuit_row = entity.row_lookup(_SELECT, "oss_circuits", "export circuit", "oss_circuit_not_found")


def present_circuit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM oss_joints WHERE circuit_id = ?"
            "   AND status NOT IN ('void','retired')) AS joints,"
            " (SELECT COUNT(*) FROM oss_faults WHERE circuit_id = ?"
            "   AND status IN ('open','investigating')) AS open_faults,"
            " (SELECT COUNT(*) FROM oss_surveys WHERE circuit_id = ?"
            "   AND status = 'verified') AS verified_surveys,"
            " (SELECT COUNT(*) FROM oss_checks WHERE circuit_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_checks",
            (row["id"],) * 4,
        )
    )
    presented["route_bp_of_distance"] = ratio_bp(
        int(row["route_milli_km"]), int(row["substation_distance_milli_km"])
    )
    presented["rating_bp_of_substation"] = ratio_bp(
        int(row["rated_milli_mva"]), int(row["substation_rated_milli_mva"])
    )
    presented["substation_status"] = row["substation_status"]
    presented.update(
        entity.int_totals(counts, "joints", "open_faults", "verified_surveys", "failed_checks")
    )
    return presented


get_circuit = entity.derived_presenter(circuit_row, present_circuit)
list_circuits = entity.presenting_lister(
    "list_circuits",
    _SELECT,
    _SPEC,
    "oss_circuits.route_milli_km, oss_circuits.code",
    (
        ("substation_code", "oss_substations.code", validate.optional_code),
        ("kind", "oss_circuits.kind", validate.choice_filter(CIRCUIT_KINDS, "kind")),
        ("status", "oss_circuits.status", validate.choice_filter(CIRCUIT_STATUSES, "status")),
    ),
    get_circuit,
)


def require_live_circuit(store: Store, code: str) -> Row:
    """Circuit row for a child record; retired/void take none."""
    row = circuit_row(store, code)
    if row["status"] in ("retired", "void"):
        raise errors.ConflictError(
            f"export circuit {code} is {row['status']}", code="oss_circuit_closed"
        )
    return row


def add_circuit(
    store: Store,
    actor: str,
    *,
    code: str,
    substation_code: str,
    kind: str,
    route_milli_km: int,
    voltage_milli_kv: int,
    conductor_milli_mm2: int,
    continuous_milli_a: int,
    rated_milli_mva: int,
    burial_target_milli_m: int,
    landing_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CIRCUIT_KINDS, "kind")
    for value, field in (
        (route_milli_km, "route"),
        (voltage_milli_kv, "voltage"),
        (conductor_milli_mm2, "conductor"),
        (continuous_milli_a, "continuous"),
        (rated_milli_mva, "rated"),
    ):
        require_positive(value, field)
    if not MIN_BURIAL_TARGET_MILLI_M <= burial_target_milli_m <= MAX_BURIAL_TARGET_MILLI_M:
        raise errors.ValidationError(
            "burial target must be between 0.5 and 5 m",
            code="oss_burial_target_out_of_range",
        )
    landing_ref = validate.optional_text(landing_ref, "landing_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        substation = substations.require_open_substation(store, substation_code)
        distance = int(substation["distance_milli_km"])
        if route_milli_km < distance:
            raise errors.ConflictError(
                f"route {route_milli_km} milli-km cannot reach shore"
                f" {distance} milli-km from {substation_code}",
                code="oss_route_shorter_than_distance",
            )
        if route_milli_km > distance * MAX_ROUTE_MULTIPLE:
            raise errors.ConflictError(
                f"route beyond {MAX_ROUTE_MULTIPLE} times the distance"
                f" to shore at {substation_code} is not a cable route",
                code="oss_route_too_long",
            )
        if voltage_milli_kv != int(substation["export_voltage_milli_kv"]):
            raise errors.ConflictError(
                f"circuit voltage {voltage_milli_kv} milli-kV does not"
                f" match export voltage"
                f" {substation['export_voltage_milli_kv']} milli-kV"
                f" at {substation_code}",
                code="oss_voltage_mismatch",
            )
        spread = substations.circuit_totals(store, substation["id"])
        if int(spread["circuits"]) >= int(substation["planned_circuits"]):
            raise errors.ConflictError(
                f"substation {substation_code} already carries its"
                f" planned {substation['planned_circuits']} live circuits",
                code="oss_circuits_full",
            )
        if landing_ref:
            clash = store.fetch_one(
                "SELECT code FROM oss_circuits WHERE substation_id = ?"
                " AND landing_ref = ?"
                " AND status NOT IN ('void','retired')"
                " ORDER BY code LIMIT 1",
                (substation["id"], landing_ref),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"circuit {clash['code']} already lands at {landing_ref}",
                    code="oss_landing_duplicate",
                )
        return entity.create_row(
            store,
            actor,
            table="oss_circuits",
            label="export circuit",
            values={
                "code": code,
                "substation_id": substation["id"],
                "kind": kind,
                "route_milli_km": route_milli_km,
                "voltage_milli_kv": voltage_milli_kv,
                "conductor_milli_mm2": conductor_milli_mm2,
                "continuous_milli_a": continuous_milli_a,
                "rated_milli_mva": rated_milli_mva,
                "burial_target_milli_m": burial_target_milli_m,
                "landing_ref": landing_ref,
                "status": "planned",
                "commissioned_by": None,
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="osscircuit.add",
            entity="oss_circuit",
            detail=f"{kind} {route_milli_km} milli-km at {substation_code}",
            present_row=lambda s, c: get_circuit(s, c),
        )


def set_circuit_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CIRCUIT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = circuit_row(store, code)
        entity.check_transition(
            "export circuit", code, str(row["status"]), target, CIRCUIT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "energised" and row["status"] == "installed":
            entity.second_person(
                row, "created_by", actor, "export circuit", code, "recorded", "energise it"
            )
            if row["substation_status"] == "retired":
                raise errors.ConflictError(
                    f"offshore substation {row['substation_code']} is retired",
                    code="oss_substation_closed",
                )
            extra = {"commissioned_by": actor, "commissioned_on": day}
        if target == "retired":
            for sql, label, error_code in (
                (
                    "SELECT code FROM oss_faults WHERE circuit_id = ?"
                    " AND status IN ('open','investigating')"
                    " ORDER BY code LIMIT 1",
                    "open fault",
                    "oss_faults_open",
                ),
                (
                    "SELECT code FROM oss_surveys WHERE circuit_id = ?"
                    " AND status = 'recorded' ORDER BY code LIMIT 1",
                    "unverified survey",
                    "oss_surveys_unverified",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"export circuit {code} still has {label} {found['code']}",
                        code=error_code,
                    )
        entity.apply_status_change(
            store,
            actor,
            table="oss_circuits",
            label="export circuit",
            row=row,
            target=target,
            transitions=CIRCUIT_TRANSITIONS,
            audit_action="osscircuit.status",
            entity="oss_circuit",
            extra=extra,
        )
        return get_circuit(store, code)
