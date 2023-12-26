"""Metered tidal output: availability judged against the resource.

An output record states, for one exact period, the gross energy,
the parasitic load the device itself consumed, the minutes the
device was available and the minutes the resource was inside its
operating envelope. Net energy and every ratio are derived: time
availability against the period, resource share against the period,
and capture against nameplate over the resource minutes only, so a
device is never blamed for a slack tide nor credited for energy the
resource could not have delivered. Gross energy is capped by
nameplate over the resource minutes and must be zero when the
resource never entered the envelope. Records may link the closed
generation window they meter; verification is second-person and
dated no earlier than the period end, and only verified output
counts toward availability reporting.
"""

from __future__ import annotations

from solvara import entity, errors, tidal, tidal_windows, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_day, parse_instant, period_seconds
from solvara.units import format_kwh, ratio_bp, require_non_negative

OUTPUT_STATUSES = ("recorded", "verified", "void")
OUTPUT_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE

_SELECT = (
    "SELECT tidal_output.*, tidal_devices.code AS device_code,"
    " tidal_devices.rated_power_w AS rated_power_w,"
    " tidal_devices.availability_target_bp AS availability_target_bp,"
    " tidal_windows.code AS window_code, sites.code AS site_code"
    " FROM tidal_output"
    " JOIN tidal_devices ON tidal_devices.id = tidal_output.device_id"
    " JOIN sites ON sites.id = tidal_devices.site_id"
    " LEFT JOIN tidal_windows ON tidal_windows.id = tidal_output.window_id"
)
_SPEC: entity.Spec = (
    "code",
    ("device", "device_code"),
    ("site", "site_code"),
    ("window", "window_code"),
    "period_start",
    "period_end",
    "gross_energy_wh",
    entity.kwh_field("gross_energy_kwh", "gross_energy_wh"),
    "parasitic_energy_wh",
    entity.kwh_field("parasitic_energy_kwh", "parasitic_energy_wh"),
    "available_minutes",
    "resource_minutes",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
output_row = entity.row_lookup(_SELECT, "tidal_output", "tidal output")


def period_minutes(row: Row) -> int:
    seconds = period_seconds(
        parse_instant(str(row["period_start"])), parse_instant(str(row["period_end"]))
    )
    return seconds // 60


def present_output(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    gross = int(row["gross_energy_wh"])
    parasitic = int(row["parasitic_energy_wh"])
    net = gross - parasitic
    minutes = period_minutes(row)
    resource = int(row["resource_minutes"])
    rated = int(row["rated_power_w"])
    presented["period_minutes"] = minutes
    presented["net_energy_wh"] = net
    presented["net_energy_kwh"] = format_kwh(net)
    presented["parasitic_share_bp"] = ratio_bp(parasitic, gross)
    presented["time_availability_bp"] = ratio_bp(int(row["available_minutes"]), minutes)
    presented["resource_share_bp"] = ratio_bp(resource, minutes)
    presented["capture_bp"] = ratio_bp(net * 60, rated * resource) if resource else None
    presented["capacity_factor_bp"] = ratio_bp(gross * 60, rated * minutes)
    presented["availability_target_bp"] = int(row["availability_target_bp"])
    availability = presented["time_availability_bp"]
    presented["meets_availability_target"] = bool(
        isinstance(availability, int) and availability >= int(row["availability_target_bp"])
    )
    return presented


get_output = entity.derived_presenter(output_row, present_output)

list_output = entity.presenting_lister(
    "list_output",
    _SELECT,
    _SPEC,
    "tidal_output.period_start, tidal_output.code",
    (
        ("device_code", "tidal_devices.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("window_code", "tidal_windows.code", validate.optional_code),
        ("status", "tidal_output.status", validate.choice_filter(OUTPUT_STATUSES, "status")),
    ),
    get_output,
)


def add_output(
    store: Store,
    actor: str,
    *,
    code: str,
    device_code: str,
    period_start: str,
    period_end: str,
    gross_energy_wh: int,
    parasitic_energy_wh: int,
    available_minutes: int,
    resource_minutes: int,
    window_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_instant(period_start, "period_start")
    end = parse_instant(period_end, "period_end")
    if end <= start:
        raise errors.ValidationError("output period end must be after start", code="bad_period")
    seconds = period_seconds(start, end)
    if seconds % 60:
        raise errors.ValidationError(
            "output period must span whole minutes", code="period_not_whole_minutes"
        )
    minutes = seconds // 60
    require_non_negative(gross_energy_wh, "gross_energy")
    require_non_negative(parasitic_energy_wh, "parasitic_energy")
    if parasitic_energy_wh > gross_energy_wh:
        raise errors.ValidationError(
            "parasitic energy cannot exceed gross energy", code="parasitic_above_gross"
        )
    for value, label in (
        (available_minutes, "available_minutes"),
        (resource_minutes, "resource_minutes"),
    ):
        require_non_negative(value, label)
        if value > minutes:
            raise errors.ValidationError(
                f"{label} {value} exceeds the {minutes}-minute period",
                code="minutes_above_period",
            )
    if not resource_minutes and gross_energy_wh:
        raise errors.ValidationError(
            "gross energy must be zero when the resource never entered the envelope",
            code="energy_without_resource",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        device = tidal.require_live_device(store, device_code)
        if gross_energy_wh * 60 > int(device["rated_power_w"]) * resource_minutes:
            raise errors.ValidationError(
                "gross energy exceeds nameplate over the resource minutes",
                code="energy_above_nameplate",
            )
        window_id = None
        if window_code is not None:
            window = tidal_windows.window_row(store, window_code)
            if int(window["device_id"]) != int(device["id"]):
                raise errors.ConflictError(
                    f"window {window_code} is not on device {device_code}",
                    code="window_device_mismatch",
                )
            if window["status"] != "closed":
                raise errors.ConflictError(
                    f"window {window_code} is {window['status']}; output meters a closed window",
                    code="window_not_closed",
                )
            if format_instant(start) < str(window["starts_at"]) or format_instant(end) > str(
                window["ends_at"]
            ):
                raise errors.ConflictError(
                    f"output period lies outside window {window_code}",
                    code="output_outside_window",
                )
            window_id = window["id"]
        clash = store.fetch_one(
            "SELECT code FROM tidal_output WHERE device_id = ?"
            " AND status != 'void' AND period_start < ? AND ? < period_end"
            " ORDER BY code LIMIT 1",
            (device["id"], format_instant(end), format_instant(start)),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"output overlaps {clash['code']} on device {device_code}",
                code="output_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="tidal_output",
            label="tidal output",
            values={
                "code": code,
                "device_id": device["id"],
                "window_id": window_id,
                "period_start": format_instant(start),
                "period_end": format_instant(end),
                "gross_energy_wh": gross_energy_wh,
                "parasitic_energy_wh": parasitic_energy_wh,
                "available_minutes": available_minutes,
                "resource_minutes": resource_minutes,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="tidaloutput.add",
            entity="tidal_output",
            detail=f"{device_code} net {gross_energy_wh - parasitic_energy_wh} Wh"
            f" availability {available_minutes}/{minutes} min",
            present_row=lambda s, c: get_output(s, c),
        )


def set_output_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person, dated) or void."""
    target = validate.require_choice(status, OUTPUT_STATUSES, "status")
    with store.transaction():
        row = output_row(store, code)
        entity.check_transition(
            "tidal output", code, str(row["status"]), target, OUTPUT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"tidal output {code} was recorded by {actor}; a second person must verify it",
            )
            day = (
                parse_day(on, "verified_on") if on else parse_instant(str(row["period_end"])).date()
            )
            if day < parse_instant(str(row["period_end"])).date():
                raise errors.ValidationError(
                    "verified_on precedes the output period end", code="verified_before_period"
                )
            extra = {"verified_by": actor, "verified_on": day.isoformat()}
        entity.apply_status_change(
            store,
            actor,
            table="tidal_output",
            label="tidal output",
            row=row,
            target=target,
            transitions=OUTPUT_TRANSITIONS,
            audit_action="tidaloutput.status",
            entity="tidal_output",
            extra=extra,
        )
        return get_output(store, code)
