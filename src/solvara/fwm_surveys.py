"""Floating wind mooring surveys: tension and offset evidence.

One row closes one date for one operating unit: mean and peak
line tension across the spread, platform offset from its nominal
position, heading, significant wave height and wind speed. The
figures must be physically possible -- peak tension at least the
mean, peak no higher than the weakest operating line's breaking
load (a line that saw more would have parted, not surveyed),
offset no further than twice the watch circle, and wave and
wind inside the envelope a floating array is surveyed in.
Tension above the design figure and offset outside the watch
circle are stored as evidence and flagged by the report, never
refused: an exceedance the register will not record is an
exceedance nobody investigates. Utilisation of design tension,
offset against the watch circle and the dynamic amplification
of peak over mean are derived, never typed. One live survey per
unit per day; verification is second-person.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import fwm_units as units
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative

SURVEY_STATUSES = ("recorded", "verified", "void")
SURVEY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
MAX_WAVE_MILLI_M = 30_000
MAX_WIND_TENTHS_MS = 800
MAX_OFFSET_WATCH_MULTIPLE = 2

_SELECT = (
    "SELECT fwm_surveys.*, fwm_units.code AS unit_code,"
    " fwm_units.status AS unit_status,"
    " fwm_units.design_tension_milli_kn AS unit_design_tension_milli_kn,"
    " fwm_units.watch_circle_milli_m AS unit_watch_circle_milli_m,"
    " sites.code AS site_code FROM fwm_surveys"
    " JOIN fwm_units ON fwm_units.id = fwm_surveys.unit_id"
    " JOIN sites ON sites.id = fwm_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "recorded_on",
    "mean_tension_milli_kn",
    entity.milli_field("mean_tension_kn", "mean_tension_milli_kn"),
    "max_tension_milli_kn",
    entity.milli_field("max_tension_kn", "max_tension_milli_kn"),
    "offset_milli_m",
    entity.milli_field("offset_m", "offset_milli_m"),
    "heading_milli_deg",
    entity.milli_field("heading_deg", "heading_milli_deg"),
    "wave_height_milli_m",
    entity.milli_field("wave_height_m", "wave_height_milli_m"),
    "wind_tenths_ms",
    entity.tenths_field("wind_ms", "wind_tenths_ms"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
survey_row = entity.row_lookup(_SELECT, "fwm_surveys", "mooring survey", "fwm_survey_not_found")


def present_survey(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    mean_kn = int(row["mean_tension_milli_kn"])
    max_kn = int(row["max_tension_milli_kn"])
    presented["tension_bp_of_design"] = ratio_bp(max_kn, int(row["unit_design_tension_milli_kn"]))
    presented["offset_bp_of_watch"] = ratio_bp(
        int(row["offset_milli_m"]), int(row["unit_watch_circle_milli_m"])
    )
    presented["dynamic_amplification_bp"] = ratio_bp(max_kn, mean_kn)
    presented["above_design_tension"] = max_kn > int(row["unit_design_tension_milli_kn"])
    presented["outside_watch_circle"] = int(row["offset_milli_m"]) > int(
        row["unit_watch_circle_milli_m"]
    )
    presented["unit_status"] = row["unit_status"]
    return presented


get_survey = entity.derived_presenter(survey_row, present_survey)
list_surveys = entity.presenting_lister(
    "list_surveys",
    _SELECT,
    _SPEC,
    "fwm_surveys.recorded_on, fwm_surveys.code",
    (
        ("unit_code", "fwm_units.code", validate.optional_code),
        (
            "status",
            "fwm_surveys.status",
            validate.choice_filter(SURVEY_STATUSES, "status"),
        ),
    ),
    get_survey,
)


def _weakest_operating_breaking(store: Store, unit_id: object) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(MIN(min_breaking_milli_kn), 0) AS weakest"
            " FROM fwm_lines WHERE unit_id = ? AND status = 'operating'",
            (unit_id,),
        )
    )
    return int(row["weakest"])


def add_survey(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    recorded_on: str,
    mean_tension_milli_kn: int,
    max_tension_milli_kn: int,
    offset_milli_m: int,
    heading_milli_deg: int,
    wave_height_milli_m: int,
    wind_tenths_ms: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    for value, field in (
        (mean_tension_milli_kn, "mean_tension"),
        (max_tension_milli_kn, "max_tension"),
        (offset_milli_m, "offset"),
        (wave_height_milli_m, "wave_height"),
    ):
        require_non_negative(value, field)
    if max_tension_milli_kn < mean_tension_milli_kn:
        raise errors.ValidationError(
            "peak tension must sit at or above mean tension",
            code="fwm_survey_peak_below_mean",
        )
    if not 0 <= heading_milli_deg <= 360_000:
        raise errors.ValidationError(
            "heading must be between 0 and 360 degrees",
            code="fwm_heading_out_of_range",
        )
    if wave_height_milli_m > MAX_WAVE_MILLI_M:
        raise errors.ValidationError(
            "significant wave height above 30 m is not a survey sea state",
            code="fwm_wave_out_of_range",
        )
    if not 0 <= wind_tenths_ms <= MAX_WIND_TENTHS_MS:
        raise errors.ValidationError(
            "wind speed must be between 0 and 80 m/s",
            code="fwm_wind_out_of_range",
        )
    recorded = parse_day(recorded_on, "recorded_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_open_unit(store, unit_code)
        if unit["status"] != "operating":
            raise errors.ConflictError(
                f"floating wind unit {unit_code} is"
                f" {unit['status']}; surveys need an operating unit",
                code="fwm_unit_not_operating",
            )
        if recorded < str(unit["starts_on"]):
            raise errors.ValidationError(
                f"recorded_on {recorded} precedes unit starts_on {unit['starts_on']}",
                code="fwm_survey_before_unit_start",
            )
        clash = store.fetch_one(
            "SELECT code FROM fwm_surveys WHERE unit_id = ?"
            " AND recorded_on = ? AND status <> 'void'"
            " ORDER BY code LIMIT 1",
            (unit["id"], recorded),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"survey {clash['code']} already covers {unit_code} on {recorded}",
                code="fwm_survey_duplicate",
            )
        weakest = _weakest_operating_breaking(store, unit["id"])
        if not weakest:
            raise errors.ConflictError(
                f"floating wind unit {unit_code} has no operating line" " to survey against",
                code="fwm_no_operating_line",
            )
        if max_tension_milli_kn > weakest:
            raise errors.ConflictError(
                f"peak tension {max_tension_milli_kn} milli-kN exceeds"
                f" the weakest operating line breaking load {weakest}"
                " milli-kN; that line would have parted",
                code="fwm_survey_tension_above_breaking",
            )
        if offset_milli_m > int(unit["watch_circle_milli_m"]) * MAX_OFFSET_WATCH_MULTIPLE:
            raise errors.ConflictError(
                f"offset {offset_milli_m} milli-m is beyond twice the"
                f" watch circle at {unit_code}",
                code="fwm_survey_offset_beyond_watch",
            )
        return entity.create_row(
            store,
            actor,
            table="fwm_surveys",
            label="mooring survey",
            values={
                "code": code,
                "unit_id": unit["id"],
                "recorded_on": recorded,
                "mean_tension_milli_kn": mean_tension_milli_kn,
                "max_tension_milli_kn": max_tension_milli_kn,
                "offset_milli_m": offset_milli_m,
                "heading_milli_deg": heading_milli_deg,
                "wave_height_milli_m": wave_height_milli_m,
                "wind_tenths_ms": wind_tenths_ms,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="fwmsurvey.add",
            entity="fwm_survey",
            detail=(
                f"{recorded} peak {max_tension_milli_kn} milli-kN"
                f" offset {offset_milli_m} milli-m"
            ),
            present_row=lambda s, c: get_survey(s, c),
        )


def set_survey_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SURVEY_STATUSES, "status")
    day = day_or_today(on, "verified_on")
    with store.transaction():
        row = survey_row(store, code)
        entity.check_transition(
            "mooring survey", code, str(row["status"]), target, SURVEY_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "mooring survey",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["recorded_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes recorded_on {row['recorded_on']}",
                    code="fwm_survey_verified_before_recorded",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="fwm_surveys",
            label="mooring survey",
            row=row,
            target=target,
            transitions=SURVEY_TRANSITIONS,
            audit_action="fwmsurvey.status",
            entity="fwm_survey",
            extra=extra,
        )
        return get_survey(store, code)
