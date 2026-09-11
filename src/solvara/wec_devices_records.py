"""Wave-energy converter devices: the array envelope.

Split from ``wec_devices`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``wec_devices``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

DEVICE_TYPES = (
    "point_absorber",
    "oscillating_water_column",
    "overtopping",
    "attenuator",
    "oscillating_surge",
)
DEVICE_STATUSES = ("draft", "active", "maintenance", "retired")
DEVICE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "maintenance")

_SELECT = (
    "SELECT wec_devices.*, sites.code AS site_code FROM wec_devices"
    " JOIN sites ON sites.id = wec_devices.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "device_type",
    "array_ref",
    "position_ref",
    "rated_kw",
    "capture_width_tenths_m",
    "water_depth_m",
    "operating_hs_tenths",
    "survival_hs_tenths",
    "commissioned_on",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
device_row = entity.row_lookup(_SELECT, "wec_devices", "WEC device", "wec_device_not_found")


def device_totals(store: Store, device_id: object) -> Row:
    """Mooring, PTO, test and survival figures from child rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM wec_moorings"
            "   WHERE device_id = ? AND status = 'installed')"
            "   AS installed_moorings,"
            " (SELECT COUNT(*) FROM wec_moorings"
            "   WHERE device_id = ? AND status = 'planned')"
            "   AS planned_moorings,"
            " (SELECT COUNT(*) FROM wec_moorings"
            "   WHERE device_id = ? AND status = 'failed')"
            "   AS failed_moorings,"
            " (SELECT COALESCE(SUM(design_load_kn), 0)"
            "   FROM wec_moorings WHERE device_id = ?"
            "   AND status = 'installed') AS mooring_design_load_kn,"
            " (SELECT COUNT(*) FROM wec_pto_systems"
            "   WHERE device_id = ? AND status = 'active')"
            "   AS active_pto_systems,"
            " (SELECT COUNT(*) FROM wec_pto_systems"
            "   WHERE device_id = ? AND status = 'isolated')"
            "   AS isolated_pto_systems,"
            " (SELECT COUNT(*) FROM wec_pto_tests t"
            "   JOIN wec_pto_systems p ON p.id = t.pto_id"
            "   WHERE p.device_id = ? AND t.status = 'verified')"
            "   AS verified_pto_tests,"
            " (SELECT COUNT(*) FROM wec_pto_tests t"
            "   JOIN wec_pto_systems p ON p.id = t.pto_id"
            "   WHERE p.device_id = ? AND t.status = 'recorded')"
            "   AS unverified_pto_tests,"
            " (SELECT MAX(t.tested_on) FROM wec_pto_tests t"
            "   JOIN wec_pto_systems p ON p.id = t.pto_id"
            "   WHERE p.device_id = ? AND t.status = 'verified')"
            "   AS latest_verified_test_on,"
            " (SELECT COUNT(*) FROM wec_survival_events"
            "   WHERE device_id = ? AND status = 'entered')"
            "   AS open_survival_events,"
            " (SELECT COUNT(*) FROM wec_survival_events"
            "   WHERE device_id = ? AND status = 'exited')"
            "   AS survival_events,"
            " (SELECT COALESCE(MAX(peak_hs_tenths), 0)"
            "   FROM wec_survival_events WHERE device_id = ?"
            "   AND status <> 'void') AS worst_survival_hs_tenths",
            (device_id,) * 12,
        )
    )


def latest_efficiency_bp(store: Store, device_id: object) -> int | None:
    """Efficiency of the newest verified PTO test, if any."""
    row = store.fetch_one(
        "SELECT t.absorbed_kw, t.electrical_kw FROM wec_pto_tests t"
        " JOIN wec_pto_systems p ON p.id = t.pto_id"
        " WHERE p.device_id = ? AND t.status = 'verified'"
        " ORDER BY t.tested_on DESC, t.code DESC LIMIT 1",
        (device_id,),
    )
    if row is None:
        return None
    return ratio_bp(int(row["electrical_kw"]), int(row["absorbed_kw"]))


def present_device(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = device_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "installed_moorings",
            "planned_moorings",
            "failed_moorings",
            "mooring_design_load_kn",
            "active_pto_systems",
            "isolated_pto_systems",
            "verified_pto_tests",
            "unverified_pto_tests",
            "open_survival_events",
            "survival_events",
            "worst_survival_hs_tenths",
        )
    )
    presented["latest_verified_test_on"] = totals["latest_verified_test_on"]
    presented["latest_efficiency_bp"] = latest_efficiency_bp(store, row["id"])
    # Rated power per metre of capture width, the headline
    # productivity figure arrays are compared on.
    presented["rated_kw_per_capture_m"] = (
        int(row["rated_kw"]) * 10 // int(row["capture_width_tenths_m"])
    )
    presented["survival_margin_tenths"] = int(row["survival_hs_tenths"]) - int(
        row["operating_hs_tenths"]
    )
    return presented


get_device = entity.derived_presenter(device_row, present_device)
list_devices = entity.presenting_lister(
    "list_devices",
    _SELECT,
    _SPEC,
    "wec_devices.commissioned_on, wec_devices.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "device_type",
            "wec_devices.device_type",
            validate.choice_filter(DEVICE_TYPES, "device_type"),
        ),
        (
            "status",
            "wec_devices.status",
            validate.choice_filter(DEVICE_STATUSES, "status"),
        ),
        ("array_ref", "wec_devices.array_ref", validate.name_filter("array_ref")),
    ),
    get_device,
)


def require_open_device(store: Store, code: str) -> Row:
    """Device row for a child record; retired devices take none."""
    row = device_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"WEC device {code} is {row['status']}",
            code="wec_device_retired",
        )
    return row
