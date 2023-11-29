"""Tracker fleets and stow events.

A tracker fleet is the moving half of a solar array: a count of
single- or dual-axis trackers with a combined rating, the wind
speed at which the fleet must stow, the angle it stows to, and the
travel limits that angle must sit inside. Fleets are planned,
activated, maintained and retired; retirement is refused while a
stow event is still open, and a fleet tied to an array may not
claim more rated power than the array itself.

A stow event records the fleet leaving tracking: wind, hail, snow,
maintenance or a grid instruction, from an instant until a second
person completes it with the energy lost while stowed. A wind stow
must be justified by a measured peak at or above the fleet's stow
threshold — pre-emptive stowing is recorded under its real reason,
not dressed as wind. Events on one fleet may not overlap, the stow
angle must sit inside the fleet's travel limits, and duration,
expected energy and loss share are derived from the stored
instants, rating and lost watt-hours.
"""

from __future__ import annotations

from solvara import entity, errors, sites, soiling, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import format_kwh, half_up_div, ratio_bp, require_non_negative, require_positive

AXIS_KINDS = ("single_axis", "dual_axis")
FLEET_STATUSES = ("planned", "active", "maintenance", "retired")
STOW_REASONS = ("wind", "hail", "snow", "maintenance", "grid")
STOW_STATUSES = ("active", "completed", "cancelled")

FLEET_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
STOW_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_FLEET_SELECT = (
    "SELECT tracker_fleets.*, sites.code AS site_code,"
    " assets.code AS asset_code FROM tracker_fleets"
    " JOIN sites ON sites.id = tracker_fleets.site_id"
    " LEFT JOIN assets ON assets.id = tracker_fleets.asset_id"
)
_FLEET_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("asset", "asset_code"),
    "axis_kind",
    "tracker_count",
    "rated_power_w",
    entity.kw_field("rated_kw", "rated_power_w"),
    "stow_wind_tenths_ms",
    entity.tenths_field("stow_wind_ms", "stow_wind_tenths_ms"),
    "stow_angle_tenths_deg",
    entity.tenths_field("stow_angle_deg", "stow_angle_tenths_deg"),
    "min_angle_tenths_deg",
    entity.tenths_field("min_angle_deg", "min_angle_tenths_deg"),
    "max_angle_tenths_deg",
    entity.tenths_field("max_angle_deg", "max_angle_tenths_deg"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
fleet_row = entity.row_lookup(_FLEET_SELECT, "tracker_fleets", "tracker fleet")

_STOW_SELECT = (
    "SELECT tracker_stow_events.*, tracker_fleets.code AS fleet_code,"
    " tracker_fleets.rated_power_w AS fleet_rated_power_w,"
    " tracker_fleets.stow_wind_tenths_ms AS fleet_stow_wind_tenths_ms,"
    " sites.code AS site_code FROM tracker_stow_events"
    " JOIN tracker_fleets ON tracker_fleets.id = tracker_stow_events.fleet_id"
    " JOIN sites ON sites.id = tracker_fleets.site_id"
)
_STOW_SPEC: entity.Spec = (
    "code",
    ("fleet", "fleet_code"),
    ("site", "site_code"),
    "reason",
    "starts_at",
    "ends_at",
    "peak_wind_tenths_ms",
    entity.tenths_field("peak_wind_ms", "peak_wind_tenths_ms"),
    "angle_tenths_deg",
    entity.tenths_field("angle_deg", "angle_tenths_deg"),
    "status",
    "created_by",
    "completed_by",
    "lost_energy_wh",
    entity.kwh_field("lost_energy_kwh", "lost_energy_wh", optional=True),
    *entity.SPEC_TAIL,
)
stow_row = entity.row_lookup(_STOW_SELECT, "tracker_stow_events", "tracker stow event")


def require_active_fleet(store: Store, code: str) -> Row:
    """Fleet row for stow activity; only active fleets stow."""
    fleet = fleet_row(store, code)
    if fleet["status"] != "active":
        raise errors.ConflictError(
            f"tracker fleet {code} is {fleet['status']}; stow events need an active fleet",
            code="fleet_not_active",
        )
    return fleet


def present_fleet(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _FLEET_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM tracker_stow_events WHERE fleet_id = ?"
            "   AND status = 'active') AS active_stows,"
            " (SELECT COUNT(*) FROM tracker_stow_events WHERE fleet_id = ?"
            "   AND status = 'completed') AS completed_stows,"
            " (SELECT COALESCE(SUM(lost_energy_wh), 0)"
            "   FROM tracker_stow_events WHERE fleet_id = ?"
            "   AND status = 'completed') AS lost_wh",
            (row["id"],) * 3,
        )
    )
    presented["rated_per_tracker_w"] = half_up_div(
        int(row["rated_power_w"]), int(row["tracker_count"])
    )
    presented["active_stow_events"] = int(totals["active_stows"])
    presented["completed_stow_events"] = int(totals["completed_stows"])
    presented["lost_energy_wh"] = int(totals["lost_wh"])
    presented["lost_energy_kwh"] = format_kwh(int(totals["lost_wh"]))
    return presented


get_fleet = entity.derived_presenter(fleet_row, present_fleet)

list_fleets = entity.presenting_lister(
    "list_fleets",
    _FLEET_SELECT,
    _FLEET_SPEC,
    "tracker_fleets.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "tracker_fleets.status", validate.choice_filter(FLEET_STATUSES, "status")),
        ("axis_kind", "tracker_fleets.axis_kind", validate.choice_filter(AXIS_KINDS, "axis_kind")),
    ),
    get_fleet,
)


def _require_angle(value: int, field: str) -> None:
    if not -900 <= value <= 900:
        raise errors.ValidationError(
            f"{field} must be between -90 and 90 degrees", code="angle_out_of_range"
        )


def add_fleet(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    axis_kind: str,
    tracker_count: int,
    rated_power_w: int,
    stow_wind_tenths_ms: int,
    stow_angle_tenths_deg: int,
    min_angle_tenths_deg: int,
    max_angle_tenths_deg: int,
    asset_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    axis_kind = validate.require_choice(axis_kind, AXIS_KINDS, "axis_kind")
    require_positive(tracker_count, "tracker_count")
    require_positive(rated_power_w, "rated_power")
    require_positive(stow_wind_tenths_ms, "stow_wind")
    _require_angle(stow_angle_tenths_deg, "stow_angle")
    _require_angle(min_angle_tenths_deg, "min_angle")
    _require_angle(max_angle_tenths_deg, "max_angle")
    if min_angle_tenths_deg >= max_angle_tenths_deg:
        raise errors.ValidationError(
            "min_angle must be below max_angle", code="angle_range_inverted"
        )
    if not min_angle_tenths_deg <= stow_angle_tenths_deg <= max_angle_tenths_deg:
        raise errors.ValidationError(
            "stow_angle must sit inside the fleet travel limits",
            code="stow_angle_outside_limits",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        asset_id = soiling.resolve_array_asset(store, site, asset_code)
        if asset_id is not None:
            asset = entity.require_written(
                store.fetch_one("SELECT rated_power_w FROM assets WHERE id = ?", (asset_id,))
            )
            if rated_power_w > int(asset["rated_power_w"]):
                raise errors.ValidationError(
                    f"fleet rating {rated_power_w} W exceeds array {asset_code}"
                    f" rating {asset['rated_power_w']} W",
                    code="fleet_above_array_rating",
                )
        return entity.create_row(
            store,
            actor,
            table="tracker_fleets",
            label="tracker fleet",
            values={
                "code": code,
                "site_id": site["id"],
                "asset_id": asset_id,
                "axis_kind": axis_kind,
                "tracker_count": tracker_count,
                "rated_power_w": rated_power_w,
                "stow_wind_tenths_ms": stow_wind_tenths_ms,
                "stow_angle_tenths_deg": stow_angle_tenths_deg,
                "min_angle_tenths_deg": min_angle_tenths_deg,
                "max_angle_tenths_deg": max_angle_tenths_deg,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="trackerfleet.add",
            entity="tracker_fleet",
            detail=f"{axis_kind} x{tracker_count} at {site_code}",
            present_row=lambda s, c: get_fleet(s, c),
        )


def set_fleet_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, FLEET_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM tracker_stow_events WHERE fleet_id = ?"
                " AND status = 'active' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"tracker fleet {code} still has open stow event {found['code']}",
                    code="fleet_stow_open",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="tracker_fleets",
        label="tracker fleet",
        lookup=fleet_row,
        code=code,
        target=target,
        transitions=FLEET_TRANSITIONS,
        audit_action="trackerfleet.status",
        entity="tracker_fleet",
        present_row=lambda s, c, _row: get_fleet(s, c),
        guard=guard,
    )


def stow_duration_seconds(row: Row) -> int | None:
    """Stow duration in seconds; None while the event is open."""
    if row["ends_at"] is None:
        return None
    start = parse_instant(str(row["starts_at"]))
    end = parse_instant(str(row["ends_at"]))
    return int((end - start).total_seconds())


def present_stow(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STOW_SPEC)
    seconds = stow_duration_seconds(row)
    presented["duration_seconds"] = seconds
    presented["duration_minutes"] = half_up_div(seconds, 60) if seconds is not None else None
    if seconds is not None and row["lost_energy_wh"] is not None:
        expected = half_up_div(int(row["fleet_rated_power_w"]) * seconds, 3600)
        presented["expected_energy_wh"] = expected
        presented["loss_share_bp"] = ratio_bp(int(row["lost_energy_wh"]), expected)
    else:
        presented["expected_energy_wh"] = None
        presented["loss_share_bp"] = None
    presented["fleet_stow_wind_tenths_ms"] = int(row["fleet_stow_wind_tenths_ms"])
    presented["wind_above_threshold"] = int(row["peak_wind_tenths_ms"]) >= int(
        row["fleet_stow_wind_tenths_ms"]
    )
    return presented


get_stow = entity.derived_presenter(stow_row, present_stow)

list_stows = entity.presenting_lister(
    "list_stows",
    _STOW_SELECT,
    _STOW_SPEC,
    "tracker_stow_events.starts_at, tracker_stow_events.code",
    (
        ("fleet_code", "tracker_fleets.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "tracker_stow_events.status", validate.choice_filter(STOW_STATUSES, "status")),
        ("reason", "tracker_stow_events.reason", validate.choice_filter(STOW_REASONS, "reason")),
    ),
    get_stow,
)


def add_stow(
    store: Store,
    actor: str,
    *,
    code: str,
    fleet_code: str,
    reason: str,
    starts_at: str,
    peak_wind_tenths_ms: int,
    angle_tenths_deg: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    reason = validate.require_choice(reason, STOW_REASONS, "reason")
    start = parse_instant(starts_at, "starts_at")
    require_non_negative(peak_wind_tenths_ms, "peak_wind")
    _require_angle(angle_tenths_deg, "angle")
    note = validate.optional_text(note, "note")
    with store.transaction():
        fleet = require_active_fleet(store, fleet_code)
        if not (
            int(fleet["min_angle_tenths_deg"])
            <= angle_tenths_deg
            <= int(fleet["max_angle_tenths_deg"])
        ):
            raise errors.ValidationError(
                f"stow angle is outside fleet {fleet_code} travel limits",
                code="stow_angle_outside_limits",
            )
        if reason == "wind" and peak_wind_tenths_ms < int(fleet["stow_wind_tenths_ms"]):
            raise errors.ValidationError(
                f"peak wind is below fleet {fleet_code} stow threshold;"
                " a wind stow must be justified by measured wind",
                code="wind_below_stow_threshold",
            )
        clash = store.fetch_one(
            "SELECT code FROM tracker_stow_events WHERE fleet_id = ?"
            " AND status != 'cancelled'"
            " AND starts_at <= ? AND (ends_at IS NULL OR ? < ends_at)"
            " ORDER BY code LIMIT 1",
            (fleet["id"], format_instant(start), format_instant(start)),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"fleet {fleet_code} already has stow event {clash['code']}" " covering this start",
                code="stow_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="tracker_stow_events",
            label="tracker stow event",
            values={
                "code": code,
                "fleet_id": fleet["id"],
                "reason": reason,
                "starts_at": format_instant(start),
                "peak_wind_tenths_ms": peak_wind_tenths_ms,
                "angle_tenths_deg": angle_tenths_deg,
                "status": "active",
                "created_by": actor,
                "note": note,
            },
            audit_action="stowevent.add",
            entity="tracker_stow_event",
            detail=f"{reason} stow on {fleet_code} from {format_instant(start)}",
            present_row=lambda s, c: get_stow(s, c),
        )


def set_stow_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    ends_at: str | None = None,
    lost_energy_wh: int | None = None,
) -> Payload:
    """active -> completed (second person, end + lost energy) or cancelled."""
    target = validate.require_choice(status, STOW_STATUSES, "status")
    with store.transaction():
        row = stow_row(store, code)
        entity.check_transition(
            "tracker stow event", code, str(row["status"]), target, STOW_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "completed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"stow event {code} was recorded by {actor};" " a second person must complete it",
            )
            if ends_at is None or lost_energy_wh is None:
                raise errors.ValidationError(
                    "completing a stow event records ends_at and lost_energy",
                    code="actuals_required",
                )
            end = parse_instant(ends_at, "ends_at")
            if end <= parse_instant(str(row["starts_at"])):
                raise errors.ValidationError("ends_at must be after starts_at", code="bad_period")
            require_non_negative(lost_energy_wh, "lost_energy")
            clash = store.fetch_one(
                "SELECT code FROM tracker_stow_events WHERE fleet_id = ?"
                " AND id != ? AND status = 'completed'"
                " AND starts_at < ? AND ? < ends_at ORDER BY code LIMIT 1",
                (row["fleet_id"], row["id"], format_instant(end), row["starts_at"]),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"stow event would overlap completed event {clash['code']}",
                    code="stow_overlap",
                )
            extra = {
                "ends_at": format_instant(end),
                "completed_by": actor,
                "lost_energy_wh": lost_energy_wh,
            }
        entity.apply_status_change(
            store,
            actor,
            table="tracker_stow_events",
            label="tracker stow event",
            row=row,
            target=target,
            transitions=STOW_TRANSITIONS,
            audit_action="stowevent.status",
            entity="tracker_stow_event",
            extra=extra,
        )
        return get_stow(store, code)
