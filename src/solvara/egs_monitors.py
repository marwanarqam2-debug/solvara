"""Microseismic monitor arrays: the detection envelope.

A monitor array fixes what induced-seismicity surveillance can
actually see at a site: one borehole geophone string, surface
array or shallow borehole network, its sensor count, depth (a
surface array sits at exactly zero), sampling rate and the
detection threshold magnitude below which no located event may
be claimed. One live array reference per site. Approval and
retirement are second-person; retirement needs no unverified
event still open against the array, and only an active array
takes new events -- a suspended network cannot quietly keep
reporting. Event counts and the largest magnitude seen are
derived from child rows, never typed.

Distinct from asset telemetry and from weather stations: this
fleet listens for rock failure during stimulation, and its
threshold is the floor of the traffic-light protocol.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

MONITOR_KINDS = ("borehole_geophone", "surface_array", "shallow_borehole")
MONITOR_STATUSES = ("draft", "active", "suspended", "retired")
MONITOR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT egs_monitors.*, sites.code AS site_code"
    " FROM egs_monitors"
    " JOIN sites ON sites.id = egs_monitors.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "array_ref",
    "kind",
    "status",
    "installed_on",
    "sensor_count",
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "sample_rate_hz",
    "detection_threshold_milli_mag",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
monitor_row = entity.row_lookup(
    _SELECT, "egs_monitors", "microseismic monitor", "egs_monitor_not_found"
)


def present_monitor(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE monitor_id = ? AND status <> 'void')"
            "   AS seismic_events,"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE monitor_id = ? AND status = 'recorded')"
            "   AS unverified_events,"
            " (SELECT COUNT(*) FROM egs_seismic_events"
            "   WHERE monitor_id = ? AND status <> 'void'"
            "   AND magnitude_milli >= 2000) AS red_events,"
            " (SELECT MAX(magnitude_milli) FROM egs_seismic_events"
            "   WHERE monitor_id = ? AND status <> 'void')"
            "   AS max_magnitude_milli",
            (row["id"],) * 4,
        )
    )
    presented.update(entity.int_totals(totals, "seismic_events", "unverified_events", "red_events"))
    presented["max_magnitude_milli"] = totals["max_magnitude_milli"]
    return presented


get_monitor = entity.derived_presenter(monitor_row, present_monitor)
list_monitors = entity.presenting_lister(
    "list_monitors",
    _SELECT,
    _SPEC,
    "egs_monitors.installed_on, egs_monitors.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "kind",
            "egs_monitors.kind",
            validate.choice_filter(MONITOR_KINDS, "kind"),
        ),
        (
            "status",
            "egs_monitors.status",
            validate.choice_filter(MONITOR_STATUSES, "status"),
        ),
    ),
    get_monitor,
)


def require_active_monitor(store: Store, code: str) -> Row:
    """Monitor row for a seismic event; only active arrays report."""
    row = monitor_row(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"microseismic monitor {code} is {row['status']};"
            " seismic events need an active array",
            code="egs_monitor_not_active",
        )
    return row


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"egs_{label}_out_of_range",
        )


def add_monitor(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    array_ref: str,
    kind: str,
    installed_on: str,
    sensor_count: int,
    depth_milli_m: int,
    sample_rate_hz: int,
    detection_threshold_milli_mag: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    array_ref = validate.require_code(array_ref, "array_ref")
    kind = validate.require_choice(kind, MONITOR_KINDS, "kind")
    installed = parse_day(installed_on, "installed_on").isoformat()
    _require_range("sensor_count", sensor_count, 1, 500)
    _require_range("depth_milli_m", depth_milli_m, 0, 8_000_000)
    _require_range("sample_rate_hz", sample_rate_hz, 10, 10_000)
    _require_range(
        "detection_threshold_milli_mag",
        detection_threshold_milli_mag,
        -3_000,
        2_000,
    )
    if kind == "surface_array" and depth_milli_m != 0:
        raise errors.ValidationError(
            "a surface array sits at the surface;" " depth_milli_m must be 0",
            code="egs_surface_array_depth",
        )
    if kind != "surface_array" and depth_milli_m == 0:
        raise errors.ValidationError(
            f"a {kind} array needs a positive depth_milli_m",
            code="egs_monitor_depth_missing",
        )
    if kind == "shallow_borehole" and depth_milli_m > 500_000:
        raise errors.ValidationError(
            "a shallow borehole array is at most 500 m deep;"
            " deeper strings are borehole_geophone",
            code="egs_shallow_borehole_too_deep",
        )
    if kind == "borehole_geophone" and sensor_count < 3:
        raise errors.ValidationError(
            "a borehole geophone string needs at least 3 sensors"
            " to locate an event in three dimensions",
            code="egs_geophone_string_too_short",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM egs_monitors WHERE site_id = ?"
            " AND array_ref = ? AND status <> 'retired'",
            (site["id"], array_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live monitor"
                f" {clash['code']} for array {array_ref}",
                code="egs_monitor_duplicate_array",
            )
        return entity.create_row(
            store,
            actor,
            table="egs_monitors",
            label="microseismic monitor",
            values={
                "code": code,
                "site_id": site["id"],
                "array_ref": array_ref,
                "kind": kind,
                "status": "draft",
                "installed_on": installed,
                "sensor_count": sensor_count,
                "depth_milli_m": depth_milli_m,
                "sample_rate_hz": sample_rate_hz,
                "detection_threshold_milli_mag": (detection_threshold_milli_mag),
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="egsmonitor.add",
            entity="egs_monitor",
            detail=f"{site_code} {kind} {array_ref}",
            present_row=lambda s, c: get_monitor(s, c),
        )


def set_monitor_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, MONITOR_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = monitor_row(store, code)
        entity.check_transition(
            "microseismic monitor",
            code,
            str(row["status"]),
            target,
            MONITOR_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes installed_on" f" {row['installed_on']}",
                    code="egs_monitor_activated_before_installed",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "microseismic monitor",
                    code,
                    "registered",
                    "approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "microseismic monitor",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes installed_on" f" {row['installed_on']}",
                    code="egs_monitor_retired_before_installed",
                )
            entity.require_no_blockers(
                store,
                row,
                "microseismic monitor",
                (
                    (
                        "SELECT code FROM egs_seismic_events"
                        " WHERE monitor_id = ?"
                        " AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified seismic event",
                        "egs_monitor_events_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="egs_monitors",
            label="microseismic monitor",
            row=row,
            target=target,
            transitions=MONITOR_TRANSITIONS,
            audit_action="egsmonitor.status",
            entity="egs_monitor",
            extra=extra,
        )
        return get_monitor(store, code)
