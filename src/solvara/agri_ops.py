"""Agrivoltaic operations: light sharing, soil records, grazing.

Light schedules state how the array shares light with the crop: a
tracker mode, the shading the array casts, and the light share the
crop still receives. A schedule may never claim more light than the
unshaded remainder, activation is a second-person approval, and an
active schedule must honour the plot's minimum-light promise without
overlapping another active schedule on the plot.

Soil records are dated moisture/irrigation/rainfall observations;
verification is second-person and only verified records count toward
water reporting. Grazing rotations move livestock through paddocks
on livestock/mixed plots under a per-type stocking-density cap, with
no two live rotations on one plot at once.
"""

from __future__ import annotations

from solvara import agrivoltaics, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_bp, require_non_negative

TRACKER_MODES = ("fixed", "single_axis", "dual_axis", "stow")
LIGHT_STATUSES = ("draft", "active", "superseded", "cancelled")
SOIL_METHODS = ("probe", "manual", "satellite")
SOIL_STATUSES = ("recorded", "verified", "void")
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
    if table not in ("light_schedules", "soil_records", "grazing_rotations"):
        raise errors.ValidationError(f"unknown agrivoltaic table: {table}", code="unknown_table")
    return (
        f"SELECT {table}.*, dual_use_plots.code AS plot_code,"  # noqa: S608
        " dual_use_plots.plot_kind AS plot_kind,"
        " dual_use_plots.area_milli_ha AS plot_area_milli_ha,"
        " dual_use_plots.min_light_bp AS min_light_bp,"
        " dual_use_plots.target_moisture_bp AS target_moisture_bp,"
        " land_parcels.code AS parcel_code, sites.code AS site_code"
        f" FROM {table}" + _PLOT_JOIN.format(table=table)
    )


_LIGHT_SPEC: entity.Spec = (
    "code",
    ("plot", "plot_code"),
    ("site", "site_code"),
    "starts_on",
    "ends_on",
    "tracker_mode",
    "shade_bp",
    entity.bp_field("shade_percent", "shade_bp"),
    "light_share_bp",
    entity.bp_field("light_share_percent", "light_share_bp"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
light_row = entity.row_lookup(plot_select("light_schedules"), "light_schedules", "light schedule")


def present_light(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LIGHT_SPEC)
    presented["unshaded_bp"] = 10_000 - int(row["shade_bp"])
    presented["light_margin_bp"] = int(row["light_share_bp"]) - int(row["min_light_bp"])
    presented["meets_min_light"] = int(row["light_share_bp"]) >= int(row["min_light_bp"])
    presented["term_days"] = (
        parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))
    ).days
    return presented


get_light = entity.derived_presenter(light_row, present_light)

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


def set_light_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (second-person approval, light promise, overlap)."""
    target = validate.require_choice(status, LIGHT_STATUSES, "status")
    day = parse_day(on, "approved_on").isoformat() if on else None
    with store.transaction():
        row = light_row(store, code)
        entity.check_transition(
            "light schedule", code, str(row["status"]), target, LIGHT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"light schedule {code} was recorded by {actor};"
                " a second person must approve it",
            )
            if int(row["light_share_bp"]) < int(row["min_light_bp"]):
                raise errors.ConflictError(
                    f"light schedule {code} gives the crop {row['light_share_bp']} bp,"
                    f" below the plot promise of {row['min_light_bp']} bp",
                    code="light_below_promise",
                )
            clash = entity.overlapping_code(
                store,
                "light_schedules",
                equals={"plot_id": row["plot_id"]},
                statuses=("active",),
                row=row,
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"light schedule {code} overlaps active schedule {clash}"
                    f" on plot {row['plot_code']}",
                    code="light_overlap",
                )
            approved_on = day or str(row["starts_on"])
            if approved_on < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"approved_on {approved_on} precedes starts_on {row['starts_on']}",
                    code="approved_before_start",
                )
            extra = {"approved_by": actor, "approved_on": approved_on}
        entity.apply_status_change(
            store,
            actor,
            table="light_schedules",
            label="light schedule",
            row=row,
            target=target,
            transitions=LIGHT_TRANSITIONS,
            audit_action="lightsched.status",
            entity="light_schedule",
            extra=extra,
        )
        return get_light(store, code)


_SOIL_SPEC: entity.Spec = (
    "code",
    ("plot", "plot_code"),
    ("site", "site_code"),
    "recorded_on",
    "moisture_bp",
    entity.bp_field("moisture_percent", "moisture_bp"),
    "irrigation_milli_mm",
    entity.milli_field("irrigation_mm", "irrigation_milli_mm"),
    "rainfall_milli_mm",
    entity.milli_field("rainfall_mm", "rainfall_milli_mm"),
    "soil_temp_milli_c",
    entity.milli_field("soil_temp_c", "soil_temp_milli_c"),
    "method",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
soil_row = entity.row_lookup(plot_select("soil_records"), "soil_records", "soil record")


def present_soil(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SOIL_SPEC)
    presented["moisture_margin_bp"] = int(row["moisture_bp"]) - int(row["target_moisture_bp"])
    presented["below_target"] = int(row["moisture_bp"]) < int(row["target_moisture_bp"])
    presented["water_in_milli_mm"] = int(row["irrigation_milli_mm"]) + int(row["rainfall_milli_mm"])
    return presented


get_soil = entity.derived_presenter(soil_row, present_soil)

list_soil = entity.presenting_lister(
    "list_soil",
    plot_select("soil_records"),
    _SOIL_SPEC,
    "soil_records.recorded_on, soil_records.code",
    (
        ("plot_code", "dual_use_plots.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "soil_records.status", validate.choice_filter(SOIL_STATUSES, "status")),
        ("method", "soil_records.method", validate.choice_filter(SOIL_METHODS, "method")),
    ),
    get_soil,
)


def add_soil(
    store: Store,
    actor: str,
    *,
    code: str,
    plot_code: str,
    recorded_on: str,
    moisture_bp: int,
    irrigation_milli_mm: int,
    rainfall_milli_mm: int,
    soil_temp_milli_c: int,
    method: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    recorded = parse_day(recorded_on, "recorded_on")
    require_bp(moisture_bp, "moisture")
    require_non_negative(irrigation_milli_mm, "irrigation_mm")
    require_non_negative(rainfall_milli_mm, "rainfall_mm")
    if not -40_000 <= soil_temp_milli_c <= 80_000:
        raise errors.ValidationError(
            "soil_temp_c must be between -40 and 80", code="temp_out_of_range"
        )
    method = validate.require_choice(method, SOIL_METHODS, "method")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plot = agrivoltaics.require_active_plot(store, plot_code)
        duplicate = store.fetch_one(
            "SELECT code FROM soil_records WHERE plot_id = ? AND recorded_on = ?"
            " AND method = ? AND status != 'void' ORDER BY code LIMIT 1",
            (plot["id"], recorded.isoformat(), method),
        )
        if duplicate is not None:
            raise errors.ConflictError(
                f"soil record {duplicate['code']} already covers plot {plot_code}"
                f" on {recorded} by {method}",
                code="soil_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="soil_records",
            label="soil record",
            values={
                "code": code,
                "plot_id": plot["id"],
                "recorded_on": recorded.isoformat(),
                "moisture_bp": moisture_bp,
                "irrigation_milli_mm": irrigation_milli_mm,
                "rainfall_milli_mm": rainfall_milli_mm,
                "soil_temp_milli_c": soil_temp_milli_c,
                "method": method,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="soilrec.add",
            entity="soil_record",
            detail=f"{method} moisture {moisture_bp} bp on {plot_code} {recorded}",
            present_row=lambda s, c: get_soil(s, c),
        )


_SOIL_DECISION = entity.DatedDecision(
    anchor_column="recorded_on",
    audit_action="soilrec.status",
    before_code="verified_before_recorded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="soil_record",
    label="soil record",
    message="soil record {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="soil_records",
    transitions={"recorded": ("verified", "void"), "verified": ("void",), "void": ()},
)


def set_soil_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SOIL_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=soil_row,
        get_one=get_soil,
        code=code,
        target=target,
        on=on,
        decision=_SOIL_DECISION,
    )
