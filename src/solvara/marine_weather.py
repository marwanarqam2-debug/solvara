"""Weather windows: forecast sea state against vessel limits.

A weather window is the go/no-go decision for work at sea, made
before departure from a forecast: significant wave height, wind
speed and visibility over a bounded period at a site, optionally for
one vessel. The limits judged against are snapshotted onto the
window — from the vessel when one is named, explicit otherwise —
and an explicit limit may tighten a vessel's limit but never relax
it, so a window can never quietly widen what a vessel may sail in.

The decision itself is second-person: the planner who proposed the
window cannot confirm it. A ``go`` is refused while any forecast
figure breaches its limit (the margins are derived and shown, so
the refusal is checkable); a ``no_go`` needs a recorded reason, so
lost days are explainable later. Confirmed ``go`` windows for one
vessel never overlap, and personnel transfers may only ride a
confirmed ``go`` window that covers their scheduled time.
"""

from __future__ import annotations

from solvara import entity, errors, marine, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_day, parse_instant, period_seconds
from solvara.units import require_non_negative, require_positive

WINDOW_STATUSES = ("proposed", "go", "no_go", "cancelled")
WINDOW_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "proposed": ("go", "no_go", "cancelled"),
    "go": ("cancelled",),
    "no_go": (),
    "cancelled": (),
}
# Longest plannable window: a week of forecast is already generous.
MAX_WINDOW_SECONDS = 7 * 24 * 3600

_SELECT = (
    "SELECT marine_weather_windows.*, sites.code AS site_code,"
    " marine_vessels.code AS vessel_code,"
    " marine_vessels.vessel_kind AS vessel_kind"
    " FROM marine_weather_windows"
    " JOIN sites ON sites.id = marine_weather_windows.site_id"
    " LEFT JOIN marine_vessels"
    " ON marine_vessels.id = marine_weather_windows.vessel_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("vessel", "vessel_code"),
    "starts_at",
    "ends_at",
    "forecast_wave_milli_m",
    entity.milli_field("forecast_wave_m", "forecast_wave_milli_m"),
    "limit_wave_milli_m",
    entity.milli_field("limit_wave_m", "limit_wave_milli_m"),
    "forecast_wind_tenths_ms",
    entity.tenths_field("forecast_wind_ms", "forecast_wind_tenths_ms"),
    "limit_wind_tenths_ms",
    entity.tenths_field("limit_wind_ms", "limit_wind_tenths_ms"),
    "forecast_visibility_milli_km",
    entity.milli_field("forecast_visibility_km", "forecast_visibility_milli_km"),
    "limit_visibility_milli_km",
    entity.milli_field("limit_visibility_km", "limit_visibility_milli_km"),
    "status",
    "decision_reason",
    "created_by",
    "decided_by",
    "decided_on",
    *entity.SPEC_TAIL,
)
window_row = entity.row_lookup(_SELECT, "marine_weather_windows", "weather window")


def window_breaches(row: Row) -> list[str]:
    """Forecast figures outside their snapshotted limits, by name."""
    breaches: list[str] = []
    if int(row["forecast_wave_milli_m"]) > int(row["limit_wave_milli_m"]):
        breaches.append("wave_height")
    if int(row["forecast_wind_tenths_ms"]) > int(row["limit_wind_tenths_ms"]):
        breaches.append("wind_speed")
    if int(row["forecast_visibility_milli_km"]) < int(row["limit_visibility_milli_km"]):
        breaches.append("visibility")
    return breaches


def present_window(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["duration_minutes"] = (
        period_seconds(parse_instant(str(row["starts_at"])), parse_instant(str(row["ends_at"])))
        // 60
    )
    presented["wave_margin_milli_m"] = int(row["limit_wave_milli_m"]) - int(
        row["forecast_wave_milli_m"]
    )
    presented["wind_margin_tenths_ms"] = int(row["limit_wind_tenths_ms"]) - int(
        row["forecast_wind_tenths_ms"]
    )
    presented["visibility_margin_milli_km"] = int(row["forecast_visibility_milli_km"]) - int(
        row["limit_visibility_milli_km"]
    )
    breaches = window_breaches(row)
    presented["breaches"] = breaches
    presented["within_limits"] = not breaches
    return presented


get_window = entity.derived_presenter(window_row, present_window)

list_windows = entity.presenting_lister(
    "list_windows",
    _SELECT,
    _SPEC,
    "marine_weather_windows.starts_at, marine_weather_windows.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("vessel_code", "marine_vessels.code", validate.optional_code),
        (
            "status",
            "marine_weather_windows.status",
            validate.choice_filter(WINDOW_STATUSES, "status"),
        ),
    ),
    get_window,
)


def _resolve_limits(
    vessel: Row | None,
    limit_wave_milli_m: int | None,
    limit_wind_tenths_ms: int | None,
    limit_visibility_milli_km: int | None,
) -> tuple[int, int, int]:
    """Snapshot limits: vessel defaults, tightened but never relaxed."""
    supplied = (limit_wave_milli_m, limit_wind_tenths_ms, limit_visibility_milli_km)
    if vessel is None:
        if any(value is None for value in supplied):
            raise errors.ValidationError(
                "a site weather window without a vessel needs explicit"
                " wave, wind and visibility limits",
                code="window_limits_required",
            )
        wave, wind, visibility = (int(value) for value in supplied if value is not None)
    else:
        wave = int(vessel["max_wave_milli_m"]) if limit_wave_milli_m is None else limit_wave_milli_m
        wind = (
            int(vessel["max_wind_tenths_ms"])
            if limit_wind_tenths_ms is None
            else limit_wind_tenths_ms
        )
        visibility = (
            int(vessel["min_visibility_milli_km"])
            if limit_visibility_milli_km is None
            else limit_visibility_milli_km
        )
        if wave > int(vessel["max_wave_milli_m"]):
            raise errors.ValidationError(
                f"limit_wave_m relaxes vessel {vessel['code']}'s wave limit;"
                " a window may tighten a vessel limit, never relax it",
                code="window_limit_relaxes_vessel",
            )
        if wind > int(vessel["max_wind_tenths_ms"]):
            raise errors.ValidationError(
                f"limit_wind_ms relaxes vessel {vessel['code']}'s wind limit",
                code="window_limit_relaxes_vessel",
            )
        if visibility < int(vessel["min_visibility_milli_km"]):
            raise errors.ValidationError(
                f"limit_visibility_km relaxes vessel {vessel['code']}'s" " visibility minimum",
                code="window_limit_relaxes_vessel",
            )
    require_positive(wave, "limit_wave_m")
    require_positive(wind, "limit_wind_ms")
    require_non_negative(visibility, "limit_visibility_km")
    return wave, wind, visibility


def add_window(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    starts_at: str,
    ends_at: str,
    forecast_wave_milli_m: int,
    forecast_wind_tenths_ms: int,
    forecast_visibility_milli_km: int,
    vessel_code: str | None = None,
    limit_wave_milli_m: int | None = None,
    limit_wind_tenths_ms: int | None = None,
    limit_visibility_milli_km: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    starts = parse_instant(starts_at, "starts_at")
    ends = parse_instant(ends_at, "ends_at")
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_at {format_instant(ends)} must be after starts_at {format_instant(starts)}",
            code="bad_period",
        )
    if period_seconds(starts, ends) > MAX_WINDOW_SECONDS:
        raise errors.ValidationError(
            "a weather window may span at most 7 days of forecast",
            code="window_too_long",
        )
    require_non_negative(forecast_wave_milli_m, "forecast_wave_m")
    require_non_negative(forecast_wind_tenths_ms, "forecast_wind_ms")
    require_non_negative(forecast_visibility_milli_km, "forecast_visibility_km")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        vessel = marine.require_live_vessel(store, vessel_code) if vessel_code else None
        if vessel is not None and int(vessel["site_id"]) != int(site["id"]):
            raise errors.ConflictError(
                f"vessel {vessel_code} is based at {vessel['site_code']}, not {site_code}",
                code="vessel_site_mismatch",
            )
        wave, wind, visibility = _resolve_limits(
            vessel, limit_wave_milli_m, limit_wind_tenths_ms, limit_visibility_milli_km
        )
        return entity.create_row(
            store,
            actor,
            table="marine_weather_windows",
            label="weather window",
            values={
                "code": code,
                "site_id": site["id"],
                "vessel_id": vessel["id"] if vessel else None,
                "starts_at": format_instant(starts),
                "ends_at": format_instant(ends),
                "forecast_wave_milli_m": forecast_wave_milli_m,
                "forecast_wind_tenths_ms": forecast_wind_tenths_ms,
                "forecast_visibility_milli_km": forecast_visibility_milli_km,
                "limit_wave_milli_m": wave,
                "limit_wind_tenths_ms": wind,
                "limit_visibility_milli_km": visibility,
                "status": "proposed",
                "created_by": actor,
                "note": note,
            },
            audit_action="wxwindow.add",
            entity="marine_weather_window",
            detail=(
                f"{format_instant(starts)}..{format_instant(ends)} at {site_code}"
                + (f" for {vessel_code}" if vessel_code else "")
            ),
            present_row=lambda s, c: get_window(s, c),
        )


def set_window_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    reason: str = "",
) -> Payload:
    """proposed -> go/no_go (second person) or cancelled.

    A go needs every forecast figure inside its limit and no other
    confirmed go window overlapping for the same vessel; a no-go
    needs its reason recorded.
    """
    target = validate.require_choice(status, WINDOW_STATUSES, "status")
    day = parse_day(on, "decided_on").isoformat() if on else None
    reason = validate.optional_text(reason, "reason")
    with store.transaction():
        row = window_row(store, code)
        entity.check_transition(
            "weather window", code, str(row["status"]), target, WINDOW_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("go", "no_go"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"weather window {code} was proposed by {actor};"
                " a second person must confirm the go/no-go decision",
            )
            decided_on = day or str(row["starts_at"])[:10]
            if decided_on > str(row["starts_at"])[:10]:
                raise errors.ValidationError(
                    f"decided_on {decided_on} is after the window starts"
                    f" {str(row['starts_at'])[:10]}; decide before departure",
                    code="decided_after_start",
                )
            if target == "go":
                breaches = window_breaches(row)
                if breaches:
                    raise errors.ConflictError(
                        f"weather window {code} breaches {', '.join(breaches)};"
                        " it cannot be confirmed go",
                        code="window_outside_limits",
                    )
                if row["vessel_id"] is not None:
                    clash = store.fetch_one(
                        "SELECT code FROM marine_weather_windows"
                        " WHERE vessel_id = ? AND status = 'go' AND id != ?"
                        " AND starts_at < ? AND ? < ends_at LIMIT 1",
                        (row["vessel_id"], row["id"], row["ends_at"], row["starts_at"]),
                    )
                    if clash is not None:
                        raise errors.ConflictError(
                            f"weather window {code} overlaps confirmed go window"
                            f" {clash['code']} for vessel {row['vessel_code']}",
                            code="window_overlap",
                        )
            if target == "no_go" and not reason:
                raise errors.ValidationError(
                    "a no-go decision needs --reason so the lost window is explainable",
                    code="no_go_reason_required",
                )
            extra = {"decided_by": actor, "decided_on": decided_on, "decision_reason": reason}
        entity.apply_status_change(
            store,
            actor,
            table="marine_weather_windows",
            label="weather window",
            row=row,
            target=target,
            transitions=WINDOW_TRANSITIONS,
            audit_action="wxwindow.status",
            entity="marine_weather_window",
            extra=extra,
        )
        return get_window(store, code)
