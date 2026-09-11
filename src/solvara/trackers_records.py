"""Tracker fleets and stow events.

Split from ``trackers`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``trackers``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, sites, soiling, validate
from solvara.entity_lifecycle import PLANNED_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kwh, half_up_div, require_positive

AXIS_KINDS = ("single_axis", "dual_axis")
FLEET_STATUSES = entity.PLANNED_STATUSES
STOW_REASONS = ("wind", "hail", "snow", "maintenance", "grid")
STOW_STATUSES = ("active", "completed", "cancelled")

FLEET_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE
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


require_active_fleet = entity.status_guard(
    fleet_row,
    "tracker fleet",
    required=("active", "fleet_not_active", "; stow events need an active fleet"),
)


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
