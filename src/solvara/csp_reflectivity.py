"""Reflectivity readings for heliostat fields.

Split from ``csp_mirrors`` at the reading seam; re-exported there.
A reading samples a field on a day by a stated method; the sample
may not exceed the field's mirror count. Verification is
second-person and dated no earlier than the reading, and only
verified readings judge a field against its reflectivity target.
"""

from __future__ import annotations

from solvara import csp_fields, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_bp, require_positive

READING_METHODS = ("portable_reflectometer", "lab_sample", "visual_estimate")
READING_STATUSES = ("recorded", "verified", "void")

READING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}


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
