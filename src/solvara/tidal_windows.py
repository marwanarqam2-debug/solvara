"""Tidal-cycle generation windows: forecast against actual resource.

A window is one slice of the tidal cycle for one active device:
phase and spring/neap regime, the predicted resource and energy,
closed second-person with the actuals. Predicted and actual energy
obey the device envelope in ``tidal``: zero outside cut-in/cut-out,
never above nameplate over the window, and windows on one device
may not overlap, so a forecast can never double-count a tide.
"""

from __future__ import annotations

from solvara import entity, errors, tidal, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_day, parse_instant, period_seconds
from solvara.units import format_kwh, ratio_bp, require_non_negative

WINDOW_PHASES = ("flood", "ebb", "high_slack", "low_slack")
WINDOW_REGIMES = ("spring", "neap", "mean")
WINDOW_STATUSES = ("open", "closed", "cancelled")
WINDOW_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("closed", "cancelled"),
    "closed": (),
    "cancelled": (),
}

_WINDOW_SELECT = (
    "SELECT tidal_windows.*, tidal_devices.code AS device_code,"
    " tidal_devices.rated_power_w AS rated_power_w,"
    " tidal_devices.min_resource_milli AS min_resource_milli,"
    " tidal_devices.rated_resource_milli AS rated_resource_milli,"
    " tidal_devices.max_resource_milli AS max_resource_milli,"
    " sites.code AS site_code FROM tidal_windows"
    " JOIN tidal_devices ON tidal_devices.id = tidal_windows.device_id"
    " JOIN sites ON sites.id = tidal_devices.site_id"
)
_WINDOW_SPEC: entity.Spec = (
    "code",
    ("device", "device_code"),
    ("site", "site_code"),
    "phase",
    "regime",
    "starts_at",
    "ends_at",
    "predicted_resource_milli",
    entity.milli_field("predicted_resource", "predicted_resource_milli"),
    "predicted_energy_wh",
    entity.kwh_field("predicted_energy_kwh", "predicted_energy_wh"),
    "status",
    "created_by",
    "closed_by",
    "closed_on",
    "actual_resource_milli",
    entity.milli_field("actual_resource", "actual_resource_milli", optional=True),
    "actual_energy_wh",
    entity.kwh_field("actual_energy_kwh", "actual_energy_wh", optional=True),
    *entity.SPEC_TAIL,
)
window_row = entity.row_lookup(_WINDOW_SELECT, "tidal_windows", "tidal window")


def _check_energy(
    device: Row, resource_milli: int, energy_wh: int, seconds: int, label: str
) -> None:
    """Envelope and nameplate rules for one window energy figure."""
    band = tidal.resource_band(device, resource_milli)
    if band in ("below_cut_in", "above_cut_out") and energy_wh:
        raise errors.ValidationError(
            f"{label} energy must be zero when the resource is {band}",
            code="energy_outside_envelope",
        )
    if energy_wh * 3600 > int(device["rated_power_w"]) * seconds:
        raise errors.ValidationError(
            f"{label} energy {format_kwh(energy_wh)} kWh exceeds nameplate" " over the window",
            code="energy_above_nameplate",
        )


def present_window(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WINDOW_SPEC)
    start = parse_instant(str(row["starts_at"]))
    end = parse_instant(str(row["ends_at"]))
    seconds = period_seconds(start, end)
    presented["duration_minutes"] = seconds // 60
    presented["predicted_band"] = tidal.resource_band(row, int(row["predicted_resource_milli"]))
    presented["predicted_capacity_factor_bp"] = ratio_bp(
        int(row["predicted_energy_wh"]) * 3600, int(row["rated_power_w"]) * seconds
    )
    if row["actual_energy_wh"] is not None:
        actual = int(row["actual_energy_wh"])
        predicted = int(row["predicted_energy_wh"])
        presented["actual_band"] = tidal.resource_band(row, int(row["actual_resource_milli"]))
        presented["actual_capacity_factor_bp"] = ratio_bp(
            actual * 3600, int(row["rated_power_w"]) * seconds
        )
        presented["forecast_ratio_bp"] = ratio_bp(actual, predicted)
        presented["variance_wh"] = actual - predicted
    else:
        presented["actual_band"] = None
        presented["actual_capacity_factor_bp"] = None
        presented["forecast_ratio_bp"] = None
        presented["variance_wh"] = None
    return presented


get_window = entity.derived_presenter(window_row, present_window)

list_windows = entity.presenting_lister(
    "list_windows",
    _WINDOW_SELECT,
    _WINDOW_SPEC,
    "tidal_windows.starts_at, tidal_windows.code",
    (
        ("device_code", "tidal_devices.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "tidal_windows.status", validate.choice_filter(WINDOW_STATUSES, "status")),
        ("phase", "tidal_windows.phase", validate.choice_filter(WINDOW_PHASES, "phase")),
        ("regime", "tidal_windows.regime", validate.choice_filter(WINDOW_REGIMES, "regime")),
    ),
    get_window,
)


def add_window(
    store: Store,
    actor: str,
    *,
    code: str,
    device_code: str,
    phase: str,
    regime: str,
    starts_at: str,
    ends_at: str,
    predicted_resource_milli: int,
    predicted_energy_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    phase = validate.require_choice(phase, WINDOW_PHASES, "phase")
    regime = validate.require_choice(regime, WINDOW_REGIMES, "regime")
    start = parse_instant(starts_at, "starts_at")
    end = parse_instant(ends_at, "ends_at")
    if end <= start:
        raise errors.ValidationError("window end must be after start", code="bad_period")
    require_non_negative(predicted_resource_milli, "predicted_resource")
    require_non_negative(predicted_energy_wh, "predicted_energy")
    note = validate.optional_text(note, "note")
    with store.transaction():
        device = tidal.require_active_device(store, device_code)
        _check_energy(
            device,
            predicted_resource_milli,
            predicted_energy_wh,
            period_seconds(start, end),
            "predicted",
        )
        clash = store.fetch_one(
            "SELECT code FROM tidal_windows WHERE device_id = ?"
            " AND status != 'cancelled' AND starts_at < ? AND ? < ends_at"
            " ORDER BY code LIMIT 1",
            (device["id"], format_instant(end), format_instant(start)),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"window overlaps {clash['code']} on device {device_code}",
                code="window_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="tidal_windows",
            label="tidal window",
            values={
                "code": code,
                "device_id": device["id"],
                "phase": phase,
                "regime": regime,
                "starts_at": format_instant(start),
                "ends_at": format_instant(end),
                "predicted_resource_milli": predicted_resource_milli,
                "predicted_energy_wh": predicted_energy_wh,
                "status": "open",
                "created_by": actor,
                "note": note,
            },
            audit_action="tidalwindow.add",
            entity="tidal_window",
            detail=f"{device_code} {phase}/{regime} predicted" f" {predicted_energy_wh} Wh",
            present_row=lambda s, c: get_window(s, c),
        )


def set_window_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    actual_resource_milli: int | None = None,
    actual_energy_wh: int | None = None,
) -> Payload:
    """open -> closed (second person, actuals) or cancelled."""
    target = validate.require_choice(status, WINDOW_STATUSES, "status")
    with store.transaction():
        row = window_row(store, code)
        entity.check_transition(
            "tidal window", code, str(row["status"]), target, WINDOW_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "closed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"tidal window {code} was opened by {actor}; a second person must close it",
            )
            if actual_resource_milli is None or actual_energy_wh is None:
                raise errors.ValidationError(
                    "closing a window needs actual resource and actual energy",
                    code="actuals_required",
                )
            require_non_negative(actual_resource_milli, "actual_resource")
            require_non_negative(actual_energy_wh, "actual_energy")
            day = parse_day(on, "closed_on") if on else parse_instant(str(row["ends_at"])).date()
            if day < parse_instant(str(row["starts_at"])).date():
                raise errors.ValidationError(
                    "closed_on precedes the window start", code="closed_before_window"
                )
            seconds = period_seconds(
                parse_instant(str(row["starts_at"])), parse_instant(str(row["ends_at"]))
            )
            _check_energy(row, actual_resource_milli, actual_energy_wh, seconds, "actual")
            extra = {
                "closed_by": actor,
                "closed_on": day.isoformat(),
                "actual_resource_milli": actual_resource_milli,
                "actual_energy_wh": actual_energy_wh,
            }
        elif actual_resource_milli is not None or actual_energy_wh is not None:
            raise errors.ValidationError(
                "actuals belong to closing a window, not cancelling it",
                code="actuals_not_allowed",
            )
        entity.apply_status_change(
            store,
            actor,
            table="tidal_windows",
            label="tidal window",
            row=row,
            target=target,
            transitions=WINDOW_TRANSITIONS,
            audit_action="tidalwindow.status",
            entity="tidal_window",
            extra=extra,
        )
        return get_window(store, code)
