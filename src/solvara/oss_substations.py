"""Offshore substations: the platform envelope itself.

A substation fixes what every export circuit, joint, survey,
thermal check and fault is judged against: the site, platform
kind, array voltage stepped up to export voltage, rating, water
depth, distance to shore and the planned circuit count.
Approval is second-person and needs a grid reference, the full
planned count of live circuits, and live circuit rating covering
the substation rating -- a platform whose cables cannot carry
its nameplate is a transformer feeding a bottleneck. Going
operating needs every planned circuit energised; retiring needs
every circuit stood down, no unverified survey or thermal check
and no open fault. Circuit cover, capacity cover and fault and
check counts are derived from child rows, never typed.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_positive

SUBSTATION_STATUSES = ("draft", "approved", "operating", "suspended", "retired")
SUBSTATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("operating", "retired"),
    "operating": ("suspended", "retired"),
    "suspended": ("operating", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "approved", "operating", "suspended")
PLATFORM_KINDS = ("jacket", "monopile", "gravity", "floating")
MIN_DEPTH_MILLI_M = 5_000
MAX_DEPTH_MILLI_M = 2_000_000
MAX_DISTANCE_MILLI_KM = 500_000
MAX_PLANNED_CIRCUITS = 6

_SELECT = (
    "SELECT oss_substations.*, sites.code AS site_code,"
    " sites.status AS site_status FROM oss_substations"
    " JOIN sites ON sites.id = oss_substations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "platform_kind",
    "array_voltage_milli_kv",
    entity.milli_field("array_voltage_kv", "array_voltage_milli_kv"),
    "export_voltage_milli_kv",
    entity.milli_field("export_voltage_kv", "export_voltage_milli_kv"),
    "rated_milli_mva",
    entity.milli_field("rated_mva", "rated_milli_mva"),
    "water_depth_milli_m",
    entity.milli_field("water_depth_m", "water_depth_milli_m"),
    "distance_milli_km",
    entity.milli_field("distance_km", "distance_milli_km"),
    "planned_circuits",
    "grid_ref",
    "starts_on",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
substation_row = entity.row_lookup(
    _SELECT, "oss_substations", "offshore substation", "oss_substation_not_found"
)


def circuit_totals(store: Store, substation_id: object) -> Row:
    """Circuit counts and rating figures from live rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(status NOT IN ('void','retired')), 0) AS circuits,"
            " COALESCE(SUM(status = 'energised'), 0) AS energised_circuits,"
            " COALESCE(SUM(status = 'maintenance'), 0)"
            "   AS maintenance_circuits,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN rated_milli_mva END), 0) AS capacity_milli_mva,"
            " COALESCE(SUM(CASE WHEN status = 'energised'"
            "   THEN rated_milli_mva END), 0) AS energised_milli_mva,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN route_milli_km END), 0) AS route_milli_km"
            " FROM oss_circuits WHERE substation_id = ?",
            (substation_id,),
        )
    )


def present_substation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    spread = circuit_totals(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM oss_faults JOIN oss_circuits"
            "   ON oss_circuits.id = oss_faults.circuit_id"
            "   WHERE oss_circuits.substation_id = ?"
            "   AND oss_faults.status IN ('open','investigating'))"
            "   AS open_faults,"
            " (SELECT COUNT(*) FROM oss_surveys JOIN oss_circuits"
            "   ON oss_circuits.id = oss_surveys.circuit_id"
            "   WHERE oss_circuits.substation_id = ?"
            "   AND oss_surveys.status = 'recorded')"
            "   AS unverified_surveys,"
            " (SELECT COUNT(*) FROM oss_checks JOIN oss_circuits"
            "   ON oss_circuits.id = oss_checks.circuit_id"
            "   WHERE oss_circuits.substation_id = ?"
            "   AND oss_checks.status = 'recorded') AS unverified_checks,"
            " (SELECT COUNT(*) FROM oss_checks JOIN oss_circuits"
            "   ON oss_circuits.id = oss_checks.circuit_id"
            "   WHERE oss_circuits.substation_id = ?"
            "   AND oss_checks.status = 'verified'"
            "   AND oss_checks.result = 'fail') AS failed_checks",
            (row["id"],) * 4,
        )
    )
    presented.update(
        entity.int_totals(
            spread,
            "circuits",
            "energised_circuits",
            "maintenance_circuits",
            "capacity_milli_mva",
            "energised_milli_mva",
            "route_milli_km",
        )
    )
    presented.update(
        entity.int_totals(
            counts, "open_faults", "unverified_surveys", "unverified_checks", "failed_checks"
        )
    )
    planned = int(row["planned_circuits"])
    presented["step_up_bp"] = ratio_bp(
        int(row["export_voltage_milli_kv"]), int(row["array_voltage_milli_kv"])
    )
    presented["circuit_cover_bp"] = ratio_bp(int(spread["circuits"]), planned)
    presented["energised_cover_bp"] = ratio_bp(int(spread["energised_circuits"]), planned)
    presented["capacity_cover_bp"] = ratio_bp(
        int(spread["capacity_milli_mva"]), int(row["rated_milli_mva"])
    )
    presented["energised_capacity_bp"] = ratio_bp(
        int(spread["energised_milli_mva"]), int(row["rated_milli_mva"])
    )
    return presented


get_substation = entity.derived_presenter(substation_row, present_substation)
list_substations = entity.presenting_lister(
    "list_substations",
    _SELECT,
    _SPEC,
    "oss_substations.starts_on, oss_substations.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "oss_substations.status", validate.choice_filter(SUBSTATION_STATUSES, "status")),
        (
            "platform_kind",
            "oss_substations.platform_kind",
            validate.choice_filter(PLATFORM_KINDS, "platform_kind"),
        ),
    ),
    get_substation,
)


def require_open_substation(store: Store, code: str) -> Row:
    """Substation row for a child record; retired ones take none."""
    row = substation_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"offshore substation {code} is {row['status']}",
            code="oss_substation_closed",
        )
    return row


def add_substation(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    platform_kind: str,
    array_voltage_milli_kv: int,
    export_voltage_milli_kv: int,
    rated_milli_mva: int,
    water_depth_milli_m: int,
    distance_milli_km: int,
    planned_circuits: int,
    starts_on: str,
    grid_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    platform_kind = validate.require_choice(platform_kind, PLATFORM_KINDS, "platform_kind")
    require_positive(array_voltage_milli_kv, "array_voltage")
    require_positive(export_voltage_milli_kv, "export_voltage")
    if export_voltage_milli_kv <= array_voltage_milli_kv:
        raise errors.ValidationError(
            "export voltage must step up from array voltage",
            code="oss_export_voltage_not_stepped_up",
        )
    require_positive(rated_milli_mva, "rated")
    if not MIN_DEPTH_MILLI_M <= water_depth_milli_m <= MAX_DEPTH_MILLI_M:
        raise errors.ValidationError(
            "water depth must be between 5 and 2000 m",
            code="oss_depth_out_of_range",
        )
    if not 0 < distance_milli_km <= MAX_DISTANCE_MILLI_KM:
        raise errors.ValidationError(
            "distance to shore must be between 0 and 500 km",
            code="oss_distance_out_of_range",
        )
    if not 1 <= planned_circuits <= MAX_PLANNED_CIRCUITS:
        raise errors.ValidationError(
            "planned circuits must be between 1 and 6",
            code="oss_planned_circuits_out_of_range",
        )
    starts = parse_day(starts_on, "starts_on").isoformat()
    grid_ref = validate.optional_text(grid_ref, "grid_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="oss_substations",
            label="offshore substation",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "status": "draft",
                "platform_kind": platform_kind,
                "array_voltage_milli_kv": array_voltage_milli_kv,
                "export_voltage_milli_kv": export_voltage_milli_kv,
                "rated_milli_mva": rated_milli_mva,
                "water_depth_milli_m": water_depth_milli_m,
                "distance_milli_km": distance_milli_km,
                "planned_circuits": planned_circuits,
                "grid_ref": grid_ref,
                "starts_on": starts,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="osssub.add",
            entity="oss_substation",
            detail=(
                f"{site_code} {platform_kind} {rated_milli_mva} milli-MVA"
                f" circuits {planned_circuits}"
            ),
            present_row=lambda s, c: get_substation(s, c),
        )


def _approval_guard(store: Store, row: Row) -> None:
    if not str(row["grid_ref"]).strip():
        raise errors.ConflictError(
            f"offshore substation {row['code']} has no grid_ref",
            code="oss_grid_ref_missing",
        )
    spread = circuit_totals(store, row["id"])
    if int(spread["circuits"]) < int(row["planned_circuits"]):
        raise errors.ConflictError(
            f"offshore substation {row['code']} has {spread['circuits']}"
            f" live circuits of {row['planned_circuits']} planned",
            code="oss_circuits_incomplete",
        )
    if int(spread["capacity_milli_mva"]) < int(row["rated_milli_mva"]):
        raise errors.ConflictError(
            f"live circuit rating {spread['capacity_milli_mva']} milli-MVA"
            f" cannot carry substation rating {row['rated_milli_mva']}"
            " milli-MVA",
            code="oss_capacity_below_rating",
        )


def _retire_guard(store: Store, row: Row) -> None:
    blockers = (
        (
            "SELECT code FROM oss_circuits WHERE substation_id = ?"
            " AND status IN ('energised','maintenance')"
            " ORDER BY code LIMIT 1",
            "circuit still energised",
            "oss_circuits_energised",
        ),
        (
            "SELECT oss_surveys.code FROM oss_surveys JOIN oss_circuits"
            " ON oss_circuits.id = oss_surveys.circuit_id"
            " WHERE oss_circuits.substation_id = ?"
            " AND oss_surveys.status = 'recorded'"
            " ORDER BY oss_surveys.code LIMIT 1",
            "unverified survey",
            "oss_surveys_unverified",
        ),
        (
            "SELECT oss_checks.code FROM oss_checks JOIN oss_circuits"
            " ON oss_circuits.id = oss_checks.circuit_id"
            " WHERE oss_circuits.substation_id = ?"
            " AND oss_checks.status = 'recorded'"
            " ORDER BY oss_checks.code LIMIT 1",
            "unverified thermal check",
            "oss_checks_unverified",
        ),
        (
            "SELECT oss_faults.code FROM oss_faults JOIN oss_circuits"
            " ON oss_circuits.id = oss_faults.circuit_id"
            " WHERE oss_circuits.substation_id = ?"
            " AND oss_faults.status IN ('open','investigating')"
            " ORDER BY oss_faults.code LIMIT 1",
            "open fault",
            "oss_faults_open",
        ),
    )
    for sql, label, error_code in blockers:
        found = store.fetch_one(sql, (row["id"],))
        if found is not None:
            raise errors.ConflictError(
                f"offshore substation {row['code']} still has {label} {found['code']}",
                code=error_code,
            )


def set_substation_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SUBSTATION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = substation_row(store, code)
        entity.check_transition(
            "offshore substation", code, str(row["status"]), target, SUBSTATION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row, "created_by", actor, "offshore substation", code, "drafted", "approve it"
            )
            _approval_guard(store, row)
            extra = {"approved_by": actor, "approved_on": day}
        if target == "operating":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            energised = int(circuit_totals(store, row["id"])["energised_circuits"])
            if energised < int(row["planned_circuits"]):
                raise errors.ConflictError(
                    f"offshore substation {code} has {energised} energised"
                    f" circuits of {row['planned_circuits']} planned",
                    code="oss_circuits_not_energised",
                )
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "offshore substation", code, "drafted", "retire it"
            )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes starts_on {row['starts_on']}",
                    code="oss_retired_before_start",
                )
            _retire_guard(store, row)
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="oss_substations",
            label="offshore substation",
            row=row,
            target=target,
            transitions=SUBSTATION_TRANSITIONS,
            audit_action="osssub.status",
            entity="oss_substation",
            extra=extra,
        )
        return get_substation(store, code)
