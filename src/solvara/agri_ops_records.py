"""Agrivoltaic operations: light sharing, soil records, grazing.

Split from ``agri_ops`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``agri_ops``, which
import surface.
"""

from __future__ import annotations

from solvara import agrivoltaics, entity, errors, sqlident, validate
from solvara.entity_lifecycle import RECORDED_VERIFIED_STATUSES
from solvara.entity_present import (
    Spec,
    bp_field,
    derived_presenter,
    present,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_bp

TRACKER_MODES = ("fixed", "single_axis", "dual_axis", "stow")
LIGHT_STATUSES = ("draft", "active", "superseded", "cancelled")
SOIL_METHODS = ("probe", "manual", "satellite")
SOIL_STATUSES = RECORDED_VERIFIED_STATUSES
ROTATION_STATUSES = ("planned", "active", "completed", "cancelled")

LIGHT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("superseded", "cancelled"),
    "superseded": (),
    "cancelled": (),
}
ROTATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
# Maximum stocking density in milli-head per hectare, by livestock type.
STOCKING_CAPS_MILLI: dict[str, int] = {
    "sheep": 12_000,
    "cattle": 2_500,
    "goats": 10_000,
    "horses": 2_000,
    "pigs": 5_000,
    "other": 5_000,
}

_PLOT_JOIN = (
    " JOIN dual_use_plots ON dual_use_plots.id = {table}.plot_id"
    " JOIN land_parcels ON land_parcels.id = dual_use_plots.parcel_id"
    " JOIN sites ON sites.id = land_parcels.site_id"
)


def plot_select(table: str) -> str:
    """Join one agrivoltaic register to its plot, parcel and site.

    ``table`` is a literal from this package, checked against the
    closed register list; values are always bound parameters.
    """
    return sqlident.joined_select_sql(
        table,
        ("light_schedules", "soil_records", "grazing_rotations"),
        "dual_use_plots.code AS plot_code,"
        " dual_use_plots.plot_kind AS plot_kind,"
        " dual_use_plots.area_milli_ha AS plot_area_milli_ha,"
        " dual_use_plots.min_light_bp AS min_light_bp,"
        " dual_use_plots.target_moisture_bp AS target_moisture_bp,"
        " land_parcels.code AS parcel_code, sites.code AS site_code",
        _PLOT_JOIN,
    )


_LIGHT_SPEC: Spec = (
    "code",
    ("plot", "plot_code"),
    ("site", "site_code"),
    "starts_on",
    "ends_on",
    "tracker_mode",
    "shade_bp",
    bp_field("shade_percent", "shade_bp"),
    "light_share_bp",
    bp_field("light_share_percent", "light_share_bp"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
light_row = entity.row_lookup(plot_select("light_schedules"), "light_schedules", "light schedule")


def present_light(_store: Store, row: Row) -> Payload:
    presented = present(row, _LIGHT_SPEC)
    presented["unshaded_bp"] = 10_000 - int(row["shade_bp"])
    presented["light_margin_bp"] = int(row["light_share_bp"]) - int(row["min_light_bp"])
    presented["meets_min_light"] = int(row["light_share_bp"]) >= int(row["min_light_bp"])
    presented["term_days"] = (
        parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))
    ).days
    return presented


get_light = derived_presenter(light_row, present_light)

list_lights = entity.presenting_lister(
    "list_lights",
    plot_select("light_schedules"),
    _LIGHT_SPEC,
    "light_schedules.starts_on, light_schedules.code",
    (
        ("plot_code", "dual_use_plots.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "light_schedules.status", validate.choice_filter(LIGHT_STATUSES, "status")),
        (
            "tracker_mode",
            "light_schedules.tracker_mode",
            validate.choice_filter(TRACKER_MODES, "tracker_mode"),
        ),
    ),
    get_light,
)


def add_light(
    store: Store,
    actor: str,
    *,
    code: str,
    plot_code: str,
    starts_on: str,
    ends_on: str,
    tracker_mode: str,
    shade_bp: int,
    light_share_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    tracker_mode = validate.require_choice(tracker_mode, TRACKER_MODES, "tracker_mode")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_on {ends} must be after starts_on {starts}", code="bad_period"
        )
    require_bp(shade_bp, "shade")
    require_bp(light_share_bp, "light_share")
    if light_share_bp + shade_bp > 10_000:
        raise errors.ValidationError(
            "light_share plus shade exceeds 100%; the crop cannot receive"
            " more light than the unshaded remainder",
            code="light_exceeds_unshaded",
        )
    if tracker_mode == "stow" and shade_bp == 0:
        raise errors.ValidationError(
            "a stowed array still shades the crop; shade must be positive in stow",
            code="stow_shade_required",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plot = agrivoltaics.require_live_plot(store, plot_code)
        if plot["plot_kind"] == "livestock":
            raise errors.ConflictError(
                f"dual-use plot {plot_code} is livestock-only; it takes no light schedules",
                code="plot_not_crop",
            )
        return entity.create_row(
            store,
            actor,
            table="light_schedules",
            label="light schedule",
            values={
                "code": code,
                "plot_id": plot["id"],
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "tracker_mode": tracker_mode,
                "shade_bp": shade_bp,
                "light_share_bp": light_share_bp,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="lightsched.add",
            entity="light_schedule",
            detail=f"{tracker_mode} {starts}..{ends} on {plot_code}",
            present_row=lambda s, c: get_light(s, c),
        )
