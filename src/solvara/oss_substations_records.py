"""Offshore substations: the platform envelope itself.

Split from ``oss_substations`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``oss_substations``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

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
