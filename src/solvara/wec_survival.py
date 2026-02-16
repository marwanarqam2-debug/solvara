"""WEC survival-mode events and the array report.

When the sea state reaches a device's survival Hs the converter
stops generating and shelters: point absorbers submerge or
detune, flaps lay flat, water columns vent. Every entry into
that configuration is an event -- forecast-driven, observed, or
a drill -- carrying the peak significant wave height and wind
seen, and the exit back to generation is a second-person
decision dated no earlier than entry, so a device is never
returned to the waves by whoever sheltered it. A forecast or
observed event must actually reach the survival threshold it
claims; only a drill may rehearse below it. One open event per
device, and an open event blocks retirement and return from
maintenance, so the register can never show a hull generating
and sheltering at once. Duration is derived from the entry and
exit dates, never typed.

The array report is one batched scan as of a date. A working
device (active or in maintenance) is a concern -- exit 1
through the CLI -- when it has no installed mooring line, a
failed line, an installed line past its inspection date, no
active PTO system, a PTO test awaiting verification, no
verified PTO test inside the last 180 days while active, a
latest verified test that failed its derived outcome, or a
survival event still open a fortnight after entry. Draft and
retired devices report without concerns: they are not yet, or
no longer, exposed to the sea.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, errors, validate
from solvara import wec_devices as devices
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, day_or_today, parse_day

TRIGGER_KINDS = ("forecast", "observed", "drill")
EVENT_STATUSES = ("entered", "exited", "void")
EVENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "entered": ("exited", "void"),
    "exited": (),
    "void": (),
}
TEST_STALE_DAYS = 180
SURVIVAL_STALE_DAYS = 14

_SELECT = (
    "SELECT wec_survival_events.*, wec_devices.code AS device_code,"
    " wec_devices.survival_hs_tenths AS survival_hs_tenths"
    " FROM wec_survival_events"
    " JOIN wec_devices ON wec_devices.id = wec_survival_events.device_id"
)
_SPEC: entity.Spec = (
    "code",
    ("device", "device_code"),
    "trigger_kind",
    "started_on",
    "peak_hs_tenths",
    "peak_wind_kmh",
    "status",
    "ended_on",
    "exited_by",
    "created_by",
    *entity.SPEC_TAIL,
)
event_row = entity.row_lookup(
    _SELECT, "wec_survival_events", "WEC survival event", "wec_survival_not_found"
)


def present_event(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["exceedance_tenths"] = int(row["peak_hs_tenths"]) - int(row["survival_hs_tenths"])
    if row["ended_on"] is None:
        presented["duration_days"] = None
    else:
        started = parse_day(str(row["started_on"]), "started_on")
        ended = parse_day(str(row["ended_on"]), "ended_on")
        presented["duration_days"] = (ended - started).days
    return presented


get_event = entity.derived_presenter(event_row, present_event)
list_events = entity.presenting_lister(
    "list_events",
    _SELECT,
    _SPEC,
    "wec_survival_events.started_on, wec_survival_events.code",
    (
        ("device_code", "wec_devices.code", validate.optional_code),
        (
            "trigger_kind",
            "wec_survival_events.trigger_kind",
            validate.choice_filter(TRIGGER_KINDS, "trigger_kind"),
        ),
        (
            "status",
            "wec_survival_events.status",
            validate.choice_filter(EVENT_STATUSES, "status"),
        ),
    ),
    get_event,
)


def add_event(
    store: Store,
    actor: str,
    *,
    code: str,
    device_code: str,
    trigger_kind: str,
    started_on: str,
    peak_hs_tenths: int,
    peak_wind_kmh: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    trigger_kind = validate.require_choice(trigger_kind, TRIGGER_KINDS, "trigger_kind")
    started = parse_day(started_on, "started_on").isoformat()
    if not 1 <= peak_hs_tenths <= 300:
        raise errors.ValidationError(
            "peak_hs_tenths must be between 1 and 300",
            code="wec_peak_hs_out_of_range",
        )
    if not 0 <= peak_wind_kmh <= 300:
        raise errors.ValidationError(
            "peak_wind_kmh must be between 0 and 300",
            code="wec_peak_wind_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        device = devices.require_operating_device(store, device_code)
        if started < str(device["commissioned_on"]):
            raise errors.ValidationError(
                f"started_on {started} precedes device commissioned_on"
                f" {device['commissioned_on']}",
                code="wec_survival_before_device",
            )
        if trigger_kind != "drill" and peak_hs_tenths < int(device["survival_hs_tenths"]):
            raise errors.ValidationError(
                f"peak Hs {peak_hs_tenths} never reaches survival Hs"
                f" {device['survival_hs_tenths']}; a {trigger_kind}"
                " entry below the threshold is a drill, not survival",
                code="wec_survival_below_threshold",
            )
        clash = store.fetch_one(
            "SELECT code FROM wec_survival_events WHERE device_id = ?" " AND status = 'entered'",
            (device["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"device {device_code} is already in survival mode" f" under event {clash['code']}",
                code="wec_survival_already_open",
            )
        return entity.create_row(
            store,
            actor,
            table="wec_survival_events",
            label="WEC survival event",
            values={
                "code": code,
                "device_id": device["id"],
                "trigger_kind": trigger_kind,
                "started_on": started,
                "peak_hs_tenths": peak_hs_tenths,
                "peak_wind_kmh": peak_wind_kmh,
                "status": "entered",
                "ended_on": None,
                "exited_by": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="wecsurvival.add",
            entity="wec_survival_event",
            detail=f"{trigger_kind} Hs {peak_hs_tenths} on {device_code}",
            present_row=lambda s, c: get_event(s, c),
        )


def set_event_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, EVENT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = event_row(store, code)
        entity.check_transition(
            "WEC survival event",
            code,
            str(row["status"]),
            target,
            EVENT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "exited":
            entity.second_person(
                row,
                "created_by",
                actor,
                "WEC survival event",
                code,
                "entered",
                "return the device to generation",
            )
            if day < str(row["started_on"]):
                raise errors.ValidationError(
                    f"ended_on {day} precedes started_on {row['started_on']}",
                    code="wec_survival_ended_before_started",
                )
            extra = {"ended_on": day, "exited_by": actor}
        entity.apply_status_change(
            store,
            actor,
            table="wec_survival_events",
            label="WEC survival event",
            row=row,
            target=target,
            transitions=EVENT_TRANSITIONS,
            audit_action="wecsurvival.status",
            entity="wec_survival_event",
            extra=extra,
        )
        return get_event(store, code)


def device_report(
    store: Store, device_type: str | None = None, as_of: str | None = None
) -> Payload:
    if device_type is not None:
        validate.require_choice(device_type, devices.DEVICE_TYPES, "device_type")
    day = date_or_today(as_of, "as_of")
    as_of_text = day.isoformat()
    stale_test_before = (day - timedelta(days=TEST_STALE_DAYS)).isoformat()
    stale_survival_before = (day - timedelta(days=SURVIVAL_STALE_DAYS)).isoformat()
    rows = store.fetch_all(
        "SELECT wec_devices.code, wec_devices.device_type,"
        " wec_devices.array_ref, wec_devices.status,"
        " wec_devices.rated_kw,"
        " (SELECT COUNT(*) FROM wec_moorings m"
        "   WHERE m.device_id = wec_devices.id"
        "   AND m.status = 'installed') AS installed_moorings,"
        " (SELECT COUNT(*) FROM wec_moorings m"
        "   WHERE m.device_id = wec_devices.id"
        "   AND m.status = 'failed') AS failed_moorings,"
        " (SELECT COUNT(*) FROM wec_moorings m"
        "   WHERE m.device_id = wec_devices.id"
        "   AND m.status = 'installed'"
        "   AND m.inspection_due_on < ?) AS overdue_inspections,"
        " (SELECT COUNT(*) FROM wec_pto_systems p"
        "   WHERE p.device_id = wec_devices.id"
        "   AND p.status = 'active') AS active_pto_systems,"
        " (SELECT COUNT(*) FROM wec_pto_tests t"
        "   JOIN wec_pto_systems p ON p.id = t.pto_id"
        "   WHERE p.device_id = wec_devices.id"
        "   AND t.status = 'recorded') AS unverified_tests,"
        " (SELECT MAX(t.tested_on) FROM wec_pto_tests t"
        "   JOIN wec_pto_systems p ON p.id = t.pto_id"
        "   WHERE p.device_id = wec_devices.id"
        "   AND t.status = 'verified') AS latest_verified_test_on,"
        " (SELECT COUNT(*) FROM wec_survival_events e"
        "   WHERE e.device_id = wec_devices.id"
        "   AND e.status = 'entered') AS open_survival_events,"
        " (SELECT MIN(e.started_on) FROM wec_survival_events e"
        "   WHERE e.device_id = wec_devices.id"
        "   AND e.status = 'entered') AS oldest_open_survival_on,"
        " (SELECT COALESCE(MAX(e.peak_hs_tenths), 0)"
        "   FROM wec_survival_events e"
        "   WHERE e.device_id = wec_devices.id"
        "   AND e.status <> 'void') AS worst_survival_hs_tenths"
        " FROM wec_devices"
        " WHERE (? IS NULL OR wec_devices.device_type = ?)"
        " ORDER BY wec_devices.code",
        (as_of_text, device_type, device_type),
    )
    device_rows: list[Payload] = []
    for row in rows:
        working = str(row["status"]) in ("active", "maintenance")
        latest_test = row["latest_verified_test_on"]
        stale_test = bool(
            str(row["status"]) == "active"
            and (latest_test is None or str(latest_test) < stale_test_before)
        )
        efficiency = devices.latest_efficiency_bp(
            store,
            entity.require_written(
                store.fetch_one(
                    "SELECT id FROM wec_devices WHERE code = ?",
                    (row["code"],),
                )
            )["id"],
        )
        failed_latest = bool(working and efficiency is not None and efficiency < 5000)
        oldest_open = row["oldest_open_survival_on"]
        stale_survival = bool(
            working and oldest_open is not None and str(oldest_open) < stale_survival_before
        )
        concern = bool(
            working
            and (
                int(row["installed_moorings"]) < 1
                or int(row["failed_moorings"]) > 0
                or int(row["overdue_inspections"]) > 0
                or int(row["active_pto_systems"]) < 1
                or int(row["unverified_tests"]) > 0
                or stale_test
                or failed_latest
                or stale_survival
            )
        )
        device_rows.append(
            {
                "device": row["code"],
                "device_type": row["device_type"],
                "array_ref": row["array_ref"],
                "status": row["status"],
                "rated_kw": int(row["rated_kw"]),
                "installed_moorings": int(row["installed_moorings"]),
                "failed_moorings": int(row["failed_moorings"]),
                "overdue_inspections": int(row["overdue_inspections"]),
                "active_pto_systems": int(row["active_pto_systems"]),
                "unverified_tests": int(row["unverified_tests"]),
                "latest_verified_test_on": latest_test,
                "latest_efficiency_bp": efficiency,
                "open_survival_events": int(row["open_survival_events"]),
                "worst_survival_hs_tenths": int(row["worst_survival_hs_tenths"]),
                "stale_test": stale_test,
                "failed_latest_test": failed_latest,
                "stale_survival": stale_survival,
                "concern": concern,
            }
        )
    return {
        "as_of": as_of_text,
        "device_type": device_type,
        "device_count": len(device_rows),
        "active_count": entity.count_where(device_rows, "status", "active"),
        "concern_count": entity.count_flag(device_rows, "concern"),
        "rated_kw": entity.total_of(device_rows, "rated_kw"),
        "installed_moorings": entity.total_of(device_rows, "installed_moorings"),
        "open_survival_events": entity.total_of(device_rows, "open_survival_events"),
        "has_wec_concern": any(bool(r["concern"]) for r in device_rows),
        "devices": device_rows,
    }
