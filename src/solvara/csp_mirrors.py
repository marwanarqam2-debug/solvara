"""Mirror washing campaigns and reflectivity readings.

A wash campaign plans a stated number of mirrors on one heliostat
field by one method over a date window. Approval is a second-person
decision and refuses a second open wash overlapping the same field,
so a field is never promised to two crews at once. Completion
records the actuals in exact integers — mirrors washed (never
beyond the plan or the field), water used (zero for dry methods,
positive for wet), cost, and reflectivity before/after in basis
points, with after never below before: a wash that made mirrors
dirtier is a measurement error to investigate, not a completion to
file. Cost and water per mirror and the reflectivity gain are
derived from those actuals, never stored.

Reflectivity readings sample a field on a day by a stated method;
the sample may not exceed the field's mirror count. Verification
is second-person and dated no earlier than the reading, and only
verified readings judge a field against its reflectivity target
in presentation and reporting.
"""

from __future__ import annotations

from solvara import csp_fields, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import (
    format_cents,
    format_milliunits,
    half_up_div,
    require_bp,
    require_non_negative,
    require_positive,
)

WASH_METHODS = ("wet", "dry", "robotic_wet", "robotic_dry", "manual")
WASH_STATUSES = ("draft", "approved", "in_progress", "completed", "cancelled")
DRY_METHODS = ("dry", "robotic_dry")
WET_METHODS = ("wet", "robotic_wet")
READING_METHODS = ("portable_reflectometer", "lab_sample", "visual_estimate")
READING_STATUSES = ("recorded", "verified", "void")

WASH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
READING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_WASH_SELECT = (
    "SELECT mirror_washes.*, heliostat_fields.code AS field_code,"
    " heliostat_fields.mirror_count AS field_mirror_count,"
    " heliostat_fields.reflectivity_target_bp AS target_bp,"
    " csp_plants.code AS plant_code, sites.code AS site_code"
    " FROM mirror_washes"
    " JOIN heliostat_fields ON heliostat_fields.id = mirror_washes.field_id"
    " JOIN csp_plants ON csp_plants.id = heliostat_fields.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_WASH_SPEC: entity.Spec = (
    "code",
    ("field", "field_code"),
    ("plant", "plant_code"),
    ("site", "site_code"),
    "method",
    "planned_mirrors",
    "starts_on",
    "ends_on",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    "completed_by",
    "completed_on",
    "washed_mirrors",
    "water_milli_l",
    entity.milli_field("water_l", "water_milli_l", optional=True),
    "cost_cents",
    entity.cents_field("cost_usd", "cost_cents", optional=True),
    "reflectivity_before_bp",
    "reflectivity_after_bp",
    *entity.SPEC_TAIL,
)
wash_row = entity.row_lookup(_WASH_SELECT, "mirror_washes", "mirror wash")

_READING_SELECT = (
    "SELECT reflectivity_readings.*, heliostat_fields.code AS field_code,"
    " heliostat_fields.reflectivity_target_bp AS target_bp,"
    " csp_plants.code AS plant_code, sites.code AS site_code"
    " FROM reflectivity_readings"
    " JOIN heliostat_fields"
    " ON heliostat_fields.id = reflectivity_readings.field_id"
    " JOIN csp_plants ON csp_plants.id = heliostat_fields.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_READING_SPEC: entity.Spec = (
    "code",
    ("field", "field_code"),
    ("plant", "plant_code"),
    ("site", "site_code"),
    "recorded_on",
    "measured_bp",
    entity.bp_field("measured_percent", "measured_bp"),
    "sample_count",
    "method",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
reading_row = entity.row_lookup(_READING_SELECT, "reflectivity_readings", "reflectivity reading")


def present_wash(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WASH_SPEC)
    presented["target_bp"] = int(row["target_bp"])
    if row["washed_mirrors"] is None:
        presented["completion_bp"] = None
        presented["reflectivity_gain_bp"] = None
        presented["cost_per_mirror_cents"] = None
        presented["water_per_mirror_milli_l"] = None
        presented["meets_target"] = None
        return presented
    washed = int(row["washed_mirrors"])
    presented["completion_bp"] = half_up_div(washed * 10_000, int(row["planned_mirrors"]))
    presented["reflectivity_gain_bp"] = int(row["reflectivity_after_bp"]) - int(
        row["reflectivity_before_bp"]
    )
    presented["cost_per_mirror_cents"] = half_up_div(int(row["cost_cents"]), washed)
    presented["cost_per_mirror_usd"] = format_cents(half_up_div(int(row["cost_cents"]), washed))
    presented["water_per_mirror_milli_l"] = half_up_div(int(row["water_milli_l"]), washed)
    presented["water_per_mirror_l"] = format_milliunits(
        half_up_div(int(row["water_milli_l"]), washed)
    )
    presented["meets_target"] = int(row["reflectivity_after_bp"]) >= int(row["target_bp"])
    return presented


get_wash = entity.derived_presenter(wash_row, present_wash)

list_washes = entity.presenting_lister(
    "list_washes",
    _WASH_SELECT,
    _WASH_SPEC,
    "mirror_washes.starts_on, mirror_washes.code",
    (
        ("field_code", "heliostat_fields.code", validate.optional_code),
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "mirror_washes.status", validate.choice_filter(WASH_STATUSES, "status")),
        ("method", "mirror_washes.method", validate.choice_filter(WASH_METHODS, "method")),
    ),
    get_wash,
)


def add_wash(
    store: Store,
    actor: str,
    *,
    code: str,
    field_code: str,
    method: str,
    planned_mirrors: int,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, WASH_METHODS, "method")
    require_positive(planned_mirrors, "planned_mirrors")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends < starts:
        raise errors.ValidationError("wash ends_on must not precede starts_on", code="bad_period")
    note = validate.optional_text(note, "note")
    with store.transaction():
        field = csp_fields.require_active_field(store, field_code)
        if planned_mirrors > int(field["mirror_count"]):
            raise errors.ConflictError(
                f"planned {planned_mirrors} mirrors exceeds field"
                f" {field_code} mirror count {field['mirror_count']}",
                code="planned_above_field",
            )
        return entity.create_row(
            store,
            actor,
            table="mirror_washes",
            label="mirror wash",
            values={
                "code": code,
                "field_id": field["id"],
                "method": method,
                "planned_mirrors": planned_mirrors,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="mirrorwash.add",
            entity="mirror_wash",
            detail=f"{method} wash of {planned_mirrors} mirrors on {field_code}",
            present_row=lambda s, c: get_wash(s, c),
        )


def _require_field_free(store: Store, row: Row) -> None:
    clash = store.fetch_one(
        "SELECT code FROM mirror_washes WHERE field_id = ? AND id != ?"
        " AND status IN ('approved','in_progress')"
        " AND starts_on <= ? AND ? <= ends_on ORDER BY code LIMIT 1",
        (row["field_id"], row["id"], row["ends_on"], row["starts_on"]),
    )
    if clash is not None:
        raise errors.ConflictError(
            f"field {row['field_code']} already has wash {clash['code']}"
            " overlapping this window",
            code="wash_overlap",
        )


def _completion_extra(
    row: Row,
    actor: str,
    day: str | None,
    washed_mirrors: int | None,
    water_milli_l: int | None,
    cost_cents: int | None,
    reflectivity_before_bp: int | None,
    reflectivity_after_bp: int | None,
) -> dict[str, object]:
    actuals = {
        "washed_mirrors": washed_mirrors,
        "water_l": water_milli_l,
        "cost": cost_cents,
        "reflectivity_before_percent": reflectivity_before_bp,
        "reflectivity_after_percent": reflectivity_after_bp,
    }
    missing = [name for name, value in actuals.items() if value is None]
    if missing:
        raise errors.ValidationError(
            f"completing a wash records its actuals; missing {', '.join(missing)}",
            code="actuals_required",
        )
    assert washed_mirrors is not None  # noqa: S101 - checked above
    assert water_milli_l is not None  # noqa: S101
    assert cost_cents is not None  # noqa: S101
    assert reflectivity_before_bp is not None  # noqa: S101
    assert reflectivity_after_bp is not None  # noqa: S101
    require_positive(washed_mirrors, "washed_mirrors")
    require_non_negative(water_milli_l, "water")
    require_non_negative(cost_cents, "cost")
    require_bp(reflectivity_before_bp, "reflectivity_before")
    require_bp(reflectivity_after_bp, "reflectivity_after")
    if washed_mirrors > int(row["planned_mirrors"]):
        raise errors.ValidationError(
            f"washed {washed_mirrors} mirrors exceeds planned" f" {row['planned_mirrors']}",
            code="washed_above_planned",
        )
    if row["method"] in DRY_METHODS and water_milli_l != 0:
        raise errors.ValidationError(
            f"a {row['method']} wash uses no water; water must be 0",
            code="dry_wash_water",
        )
    if row["method"] in WET_METHODS and water_milli_l == 0:
        raise errors.ValidationError(
            f"a {row['method']} wash records its water; water must be positive",
            code="wet_wash_no_water",
        )
    if reflectivity_after_bp < reflectivity_before_bp:
        raise errors.ValidationError(
            "reflectivity after washing is below before; investigate"
            " the measurement instead of filing the completion",
            code="reflectivity_regressed",
        )
    completed_on = day or str(row["ends_on"])
    if completed_on < str(row["starts_on"]):
        raise errors.ValidationError(
            f"completed_on {completed_on} precedes starts_on {row['starts_on']}",
            code="completed_before_start",
        )
    return {
        "completed_by": actor,
        "completed_on": completed_on,
        "washed_mirrors": washed_mirrors,
        "water_milli_l": water_milli_l,
        "cost_cents": cost_cents,
        "reflectivity_before_bp": reflectivity_before_bp,
        "reflectivity_after_bp": reflectivity_after_bp,
    }


def set_wash_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    washed_mirrors: int | None = None,
    water_milli_l: int | None = None,
    cost_cents: int | None = None,
    reflectivity_before_bp: int | None = None,
    reflectivity_after_bp: int | None = None,
) -> Payload:
    """draft -> approved (2nd person) -> in_progress -> completed
    (actuals recorded), or cancelled."""
    target = validate.require_choice(status, WASH_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else None
    with store.transaction():
        row = wash_row(store, code)
        entity.check_transition("mirror wash", code, str(row["status"]), target, WASH_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"mirror wash {code} was drafted by {actor};" " a second person must approve it",
            )
            csp_fields.require_active_field(store, str(row["field_code"]))
            _require_field_free(store, row)
            extra = {"approved_by": actor, "approved_on": day or str(row["starts_on"])}
        if target == "in_progress":
            _require_field_free(store, row)
        if target == "completed":
            extra = _completion_extra(
                row,
                actor,
                day,
                washed_mirrors,
                water_milli_l,
                cost_cents,
                reflectivity_before_bp,
                reflectivity_after_bp,
            )
        entity.apply_status_change(
            store,
            actor,
            table="mirror_washes",
            label="mirror wash",
            row=row,
            target=target,
            transitions=WASH_TRANSITIONS,
            audit_action="mirrorwash.status",
            entity="mirror_wash",
            extra=extra,
        )
        return get_wash(store, code)


def present_reading(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _READING_SPEC)
    presented["target_bp"] = int(row["target_bp"])
    presented["shortfall_bp"] = int(row["target_bp"]) - int(row["measured_bp"])
    presented["below_target"] = int(row["measured_bp"]) < int(row["target_bp"])
    return presented


get_reading = entity.derived_presenter(reading_row, present_reading)

list_readings = entity.presenting_lister(
    "list_readings",
    _READING_SELECT,
    _READING_SPEC,
    "reflectivity_readings.recorded_on, reflectivity_readings.code",
    (
        ("field_code", "heliostat_fields.code", validate.optional_code),
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "reflectivity_readings.status",
            validate.choice_filter(READING_STATUSES, "status"),
        ),
        (
            "method",
            "reflectivity_readings.method",
            validate.choice_filter(READING_METHODS, "method"),
        ),
    ),
    get_reading,
)


def add_reading(
    store: Store,
    actor: str,
    *,
    code: str,
    field_code: str,
    recorded_on: str,
    measured_bp: int,
    sample_count: int,
    method: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(recorded_on, "recorded_on")
    require_bp(measured_bp, "measured_reflectivity")
    require_positive(sample_count, "sample_count")
    method = validate.require_choice(method, READING_METHODS, "method")
    note = validate.optional_text(note, "note")
    with store.transaction():
        field = csp_fields.require_active_field(store, field_code)
        if sample_count > int(field["mirror_count"]):
            raise errors.ConflictError(
                f"sample of {sample_count} mirrors exceeds field"
                f" {field_code} mirror count {field['mirror_count']}",
                code="sample_above_field",
            )
        clash = store.fetch_one(
            "SELECT code FROM reflectivity_readings WHERE field_id = ?"
            " AND recorded_on = ? AND method = ? AND status != 'void'"
            " ORDER BY code LIMIT 1",
            (field["id"], day.isoformat(), method),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"field {field_code} already has {method} reading" f" {clash['code']} on {day}",
                code="reading_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="reflectivity_readings",
            label="reflectivity reading",
            values={
                "code": code,
                "field_id": field["id"],
                "recorded_on": day.isoformat(),
                "measured_bp": measured_bp,
                "sample_count": sample_count,
                "method": method,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="reflectivity.add",
            entity="reflectivity_reading",
            detail=f"{field_code} reflectivity {measured_bp} bp on {day}",
            present_row=lambda s, c: get_reading(s, c),
        )


_READING_DECISION = entity.DatedDecision(
    anchor_column="recorded_on",
    audit_action="reflectivity.status",
    before_code="verified_before_recorded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="reflectivity_reading",
    label="reflectivity reading",
    message="reflectivity reading {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="reflectivity_readings",
    transitions=READING_TRANSITIONS,
)


def set_reading_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> verified (second person, dated) or void."""
    target = validate.require_choice(status, READING_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=reading_row,
        get_one=get_reading,
        code=code,
        target=target,
        on=on,
        decision=_READING_DECISION,
    )
