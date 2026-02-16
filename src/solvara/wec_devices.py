"""Wave-energy converter devices: the array envelope.

A device fixes what every mooring, power take-off (PTO) system,
PTO test and survival-mode event under it is judged against: the
site and array position it occupies, its conversion principle
(point absorber, oscillating water column, overtopping,
attenuator or oscillating surge), rated power, capture width,
water depth, and the sea-state envelope -- the significant wave
height (Hs, in tenths of a metre) it may generate in and the
higher Hs at which it must be in survival mode instead. One live
device per site position, so two hulls can never be registered
on the same mooring spread. Approval is second-person and needs
the hardware that makes generation safe already in place: at
least one installed mooring line and one active PTO system, so
a device never goes active unmoored or with nothing converting
its motion. Retirement is second-person and blocked by an open
survival event, a live PTO system or a mooring still planned or
installed, so a hull never leaves the register while its
station-keeping is unresolved. Mooring, PTO, test and survival
counts, the latest verified conversion efficiency and the worst
survival sea state seen are derived from child rows, never
typed. Distinct from tidal stream turbines (rotor in a current,
no survival sea state) and offshore substations (export plant,
not generation).
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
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


def require_operating_device(store: Store, code: str) -> Row:
    """Device row for survival entry; only a working hull shelters."""
    row = require_open_device(store, code)
    if row["status"] not in ("active", "maintenance"):
        raise errors.ConflictError(
            f"WEC device {code} is {row['status']};"
            " only an active or maintenance device enters survival mode",
            code="wec_device_not_operating",
        )
    return row


def _band(value: int, low: int, high: int, label: str, code: str) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=code,
        )


def add_device(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    device_type: str,
    array_ref: str,
    position_ref: str,
    rated_kw: int,
    capture_width_tenths_m: int,
    water_depth_m: int,
    operating_hs_tenths: int,
    survival_hs_tenths: int,
    commissioned_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    device_type = validate.require_choice(device_type, DEVICE_TYPES, "device_type")
    array_ref = validate.require_name(array_ref, "array_ref", max_len=80)
    position_ref = validate.require_name(position_ref, "position_ref", max_len=80)
    _band(rated_kw, 10, 5000, "rated_kw", "wec_rated_kw_out_of_range")
    _band(
        capture_width_tenths_m,
        10,
        2000,
        "capture_width_tenths_m",
        "wec_capture_width_out_of_range",
    )
    _band(water_depth_m, 5, 300, "water_depth_m", "wec_water_depth_out_of_range")
    _band(
        operating_hs_tenths,
        5,
        80,
        "operating_hs_tenths",
        "wec_operating_hs_out_of_range",
    )
    _band(
        survival_hs_tenths,
        10,
        250,
        "survival_hs_tenths",
        "wec_survival_hs_out_of_range",
    )
    if survival_hs_tenths <= operating_hs_tenths:
        raise errors.ValidationError(
            "survival Hs must exceed operating Hs; a device cannot"
            " shelter inside its own generating envelope",
            code="wec_survival_not_above_operating",
        )
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM wec_devices WHERE site_id = ?"
            " AND position_ref = ? AND status <> 'retired'",
            (site["id"], position_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"position {position_ref} at {site_code} already"
                f" holds live device {clash['code']}",
                code="wec_position_occupied",
            )
        return entity.create_row(
            store,
            actor,
            table="wec_devices",
            label="WEC device",
            values={
                "code": code,
                "site_id": site["id"],
                "device_type": device_type,
                "array_ref": array_ref,
                "position_ref": position_ref,
                "rated_kw": rated_kw,
                "capture_width_tenths_m": capture_width_tenths_m,
                "water_depth_m": water_depth_m,
                "operating_hs_tenths": operating_hs_tenths,
                "survival_hs_tenths": survival_hs_tenths,
                "commissioned_on": commissioned,
                "status": "draft",
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="wecdevice.add",
            entity="wec_device",
            detail=f"{device_type} {rated_kw}kW at {site_code}/{position_ref}",
            present_row=lambda s, c: get_device(s, c),
        )


def _approval_guard(store: Store, row: Row) -> None:
    totals = device_totals(store, row["id"])
    if int(totals["installed_moorings"]) < 1:
        raise errors.ConflictError(
            f"WEC device {row['code']} has no installed mooring line",
            code="wec_no_installed_mooring",
        )
    if int(totals["failed_moorings"]) > 0:
        raise errors.ConflictError(
            f"WEC device {row['code']} has a failed mooring line",
            code="wec_failed_mooring",
        )
    if int(totals["active_pto_systems"]) < 1:
        raise errors.ConflictError(
            f"WEC device {row['code']} has no active PTO system",
            code="wec_no_active_pto",
        )


def _retire_guard(store: Store, row: Row) -> None:
    blockers = (
        (
            "SELECT code FROM wec_survival_events"
            " WHERE device_id = ? AND status = 'entered'"
            " ORDER BY code LIMIT 1",
            "open survival event",
            "wec_survival_event_open",
        ),
        (
            "SELECT code FROM wec_pto_systems"
            " WHERE device_id = ? AND status IN ('active','isolated')"
            " ORDER BY code LIMIT 1",
            "live PTO system",
            "wec_pto_live",
        ),
        (
            "SELECT code FROM wec_moorings"
            " WHERE device_id = ? AND status IN ('planned','installed')"
            " ORDER BY code LIMIT 1",
            "unresolved mooring line",
            "wec_mooring_live",
        ),
    )
    entity.require_no_blockers(store, row, "WEC device", blockers)


def set_device_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, DEVICE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = device_row(store, code)
        entity.check_transition(
            "WEC device",
            code,
            str(row["status"]),
            target,
            DEVICE_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active" and row["status"] == "draft":
            entity.second_person(
                row,
                "created_by",
                actor,
                "WEC device",
                code,
                "drafted",
                "approve it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"approved_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="wec_approved_before_commissioned",
                )
            _approval_guard(store, row)
            extra = {"approved_by": actor, "approved_on": day}
        if target == "active" and row["status"] == "maintenance":
            totals = device_totals(store, row["id"])
            if int(totals["failed_moorings"]) > 0:
                raise errors.ConflictError(
                    f"WEC device {code} returns with a failed mooring line",
                    code="wec_failed_mooring",
                )
            if int(totals["open_survival_events"]) > 0:
                raise errors.ConflictError(
                    f"WEC device {code} is still in survival mode",
                    code="wec_survival_event_open",
                )
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "WEC device",
                code,
                "drafted",
                "retire it",
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on" f" {row['commissioned_on']}",
                    code="wec_retired_before_commissioned",
                )
            _retire_guard(store, row)
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="wec_devices",
            label="WEC device",
            row=row,
            target=target,
            transitions=DEVICE_TRANSITIONS,
            audit_action="wecdevice.status",
            entity="wec_device",
            extra=extra,
        )
        return get_device(store, code)
