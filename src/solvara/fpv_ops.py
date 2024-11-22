"""Algae/biofouling cases and mooring inspections.

A biofouling case names the array, what is growing on it, how much
of the float field it covers and how severe it is; it moves
reported -> investigating -> cleaning -> cleared -> closed, and
closing is a second-person dated decision. A completed cleaning
boat trip may clear a case in cleaning (see fpv_boats), so the
clearance is earned on the water, not declared. Mooring
inspections record line tension and wear against the mooring's
rated load: tension past rating is flagged, never refused, and
verification is second-person.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_decisions import (
    DatedDecision,
    second_person_dated_status,
)
from solvara.entity_lifecycle import (
    RECORDED_VERIFIED_LIFECYCLE,
    apply_status_change,
    check_transition,
    require_second_person,
)
from solvara.entity_present import (
    Spec,
    bp_field,
    derived_presenter,
    milli_field,
    present,
)
from solvara.fpv_arrays import require_live_array, require_live_mooring
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative

FOULING_KINDS = ("algae", "biofilm", "mussels", "weed", "debris")
FOULING_SEVERITIES = ("minor", "major", "critical")
FOULING_STATUSES = ("reported", "investigating", "cleaning", "cleared", "closed")
FOULING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating", "cleaning"),
    "investigating": ("cleaning",),
    "cleaning": ("cleared",),
    "cleared": ("closed",),
    "closed": (),
}
INSPECTION_RESULTS = ("pass", "fail")
INSPECTION_STATUSES = ("recorded", "verified", "void")
INSPECTION_TRANSITIONS = RECORDED_VERIFIED_LIFECYCLE

_FOULING_SELECT = (
    "SELECT fpv_biofouling.*, fpv_arrays.code AS array_code,"
    " fpv_arrays.footprint_m2 AS footprint_m2,"
    " fpv_reservoirs.code AS reservoir_code FROM fpv_biofouling"
    " JOIN fpv_arrays ON fpv_arrays.id = fpv_biofouling.array_id"
    " JOIN fpv_reservoirs ON fpv_reservoirs.id = fpv_arrays.reservoir_id"
)
_FOULING_SPEC: Spec = (
    "code",
    ("array", "array_code"),
    ("reservoir", "reservoir_code"),
    "observed_on",
    "kind",
    "coverage_bp",
    bp_field("coverage_percent", "coverage_bp"),
    "severity",
    "status",
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
fouling_row = entity.row_lookup(_FOULING_SELECT, "fpv_biofouling", "biofouling case")


def present_fouling(_store: Store, row: Row) -> Payload:
    presented = present(row, _FOULING_SPEC)
    presented["open"] = row["status"] != "closed"
    # Fouled float area: coverage share of the array footprint.
    presented["fouled_area_m2"] = int(row["footprint_m2"]) * int(row["coverage_bp"]) // 10000
    return presented


get_fouling = derived_presenter(fouling_row, present_fouling)
list_fouling = entity.presenting_lister(
    "list_fouling",
    _FOULING_SELECT,
    _FOULING_SPEC,
    "fpv_biofouling.observed_on, fpv_biofouling.code",
    (
        ("array_code", "fpv_arrays.code", validate.optional_code),
        (
            "reservoir_code",
            "fpv_reservoirs.code",
            validate.optional_code,
        ),
        (
            "status",
            "fpv_biofouling.status",
            validate.choice_filter(FOULING_STATUSES, "status"),
        ),
        (
            "severity",
            "fpv_biofouling.severity",
            validate.choice_filter(FOULING_SEVERITIES, "severity"),
        ),
    ),
    get_fouling,
)


def add_fouling(
    store: Store,
    actor: str,
    *,
    code: str,
    array_code: str,
    observed_on: str,
    kind: str,
    coverage_bp: int,
    severity: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(observed_on, "observed_on").isoformat()
    kind = validate.require_choice(kind, FOULING_KINDS, "kind")
    if not 1 <= coverage_bp <= 10000:
        raise errors.ValidationError(
            "coverage must be between 0.01% and 100%",
            code="coverage_out_of_range",
        )
    severity = validate.require_choice(severity, FOULING_SEVERITIES, "severity")
    note = validate.optional_text(note, "note")
    with store.transaction():
        array = require_live_array(store, array_code)
        return entity.create_row(
            store,
            actor,
            table="fpv_biofouling",
            label="biofouling case",
            values={
                "code": code,
                "array_id": array["id"],
                "observed_on": day,
                "kind": kind,
                "coverage_bp": coverage_bp,
                "severity": severity,
                "status": "reported",
                "created_by": actor,
                "closed_by": None,
                "closed_on": None,
                "note": note,
            },
            audit_action="fpvfouling.add",
            entity="fpv_biofouling",
            detail=f"{severity} {kind} on {array_code} at {day}",
            present_row=lambda s, c: get_fouling(s, c),
        )


def set_fouling_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, FOULING_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = fouling_row(store, code)
        check_transition("biofouling case", code, str(row["status"]), target, FOULING_TRANSITIONS)
        if day < str(row["observed_on"]):
            raise errors.ValidationError(
                f"on {day} precedes observed_on {row['observed_on']}",
                code="fouling_status_before_observed",
            )
        extra: dict[str, object] = {}
        if target == "closed":
            require_second_person(
                row["created_by"],
                actor,
                f"biofouling case {code} was reported by {actor};" " a second person must close it",
            )
            extra = {"closed_by": actor, "closed_on": day}
        apply_status_change(
            store,
            actor,
            table="fpv_biofouling",
            label="biofouling case",
            row=row,
            target=target,
            transitions=FOULING_TRANSITIONS,
            audit_action="fpvfouling.status",
            entity="fpv_biofouling",
            extra=extra,
        )
        return get_fouling(store, code)


_INSPECTION_SELECT = (
    "SELECT fpv_mooring_inspections.*, fpv_moorings.code AS mooring_code,"
    " fpv_moorings.rated_load_milli_kn AS rated_load_milli_kn,"
    " fpv_arrays.code AS array_code FROM fpv_mooring_inspections"
    " JOIN fpv_moorings ON fpv_moorings.id = fpv_mooring_inspections.mooring_id"
    " JOIN fpv_arrays ON fpv_arrays.id = fpv_moorings.array_id"
)
_INSPECTION_SPEC: Spec = (
    "code",
    ("mooring", "mooring_code"),
    ("array", "array_code"),
    "inspected_on",
    "tension_milli_kn",
    milli_field("tension_kn", "tension_milli_kn"),
    "wear_bp",
    bp_field("wear_percent", "wear_bp"),
    "result",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
inspection_row = entity.row_lookup(
    _INSPECTION_SELECT, "fpv_mooring_inspections", "mooring inspection"
)


def present_inspection(_store: Store, row: Row) -> Payload:
    presented = present(row, _INSPECTION_SPEC)
    tension = int(row["tension_milli_kn"])
    rated = int(row["rated_load_milli_kn"])
    presented["tension_bp_of_rated"] = ratio_bp(tension, rated)
    presented["over_tension"] = tension > rated
    return presented


get_inspection = derived_presenter(inspection_row, present_inspection)
list_inspections = entity.presenting_lister(
    "list_inspections",
    _INSPECTION_SELECT,
    _INSPECTION_SPEC,
    "fpv_mooring_inspections.inspected_on, fpv_mooring_inspections.code",
    (
        ("mooring_code", "fpv_moorings.code", validate.optional_code),
        ("array_code", "fpv_arrays.code", validate.optional_code),
        (
            "status",
            "fpv_mooring_inspections.status",
            validate.choice_filter(INSPECTION_STATUSES, "status"),
        ),
        (
            "result",
            "fpv_mooring_inspections.result",
            validate.choice_filter(INSPECTION_RESULTS, "result"),
        ),
    ),
    get_inspection,
)


def add_inspection(
    store: Store,
    actor: str,
    *,
    code: str,
    mooring_code: str,
    inspected_on: str,
    tension_milli_kn: int,
    wear_bp: int,
    result: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(inspected_on, "inspected_on").isoformat()
    require_non_negative(tension_milli_kn, "tension")
    if not 0 <= wear_bp <= 10000:
        raise errors.ValidationError("wear must be between 0% and 100%", code="wear_out_of_range")
    result = validate.require_choice(result, INSPECTION_RESULTS, "result")
    note = validate.optional_text(note, "note")
    with store.transaction():
        mooring = require_live_mooring(store, mooring_code)
        return entity.create_row(
            store,
            actor,
            table="fpv_mooring_inspections",
            label="mooring inspection",
            values={
                "code": code,
                "mooring_id": mooring["id"],
                "inspected_on": day,
                "tension_milli_kn": tension_milli_kn,
                "wear_bp": wear_bp,
                "result": result,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="fpvinspect.add",
            entity="fpv_mooring_inspection",
            detail=f"{result} on {mooring_code} at {day}",
            present_row=lambda s, c: get_inspection(s, c),
        )


_INSPECTION_DECISION = DatedDecision(
    anchor_column="inspected_on",
    audit_action="fpvinspect.status",
    before_code="verified_before_inspected",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="fpv_mooring_inspection",
    label="mooring inspection",
    message="mooring inspection {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="fpv_mooring_inspections",
    transitions=INSPECTION_TRANSITIONS,
)


def set_inspection_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, INSPECTION_STATUSES, "status")
    return second_person_dated_status(
        store,
        actor,
        lookup=inspection_row,
        get_one=get_inspection,
        code=code,
        target=target,
        on=on,
        decision=_INSPECTION_DECISION,
    )
