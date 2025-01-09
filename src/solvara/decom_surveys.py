"""Restoration surveys: measured proof the land came back.

Soil, water, vegetation, erosion, biodiversity and contamination
surveys score the site against a declared threshold; the result
derives from score versus threshold, never from a typed verdict,
and verification is second-person. A verified passing ``final``
survey is one of the completion gates, and surveys may still be
recorded after completion because post-restoration monitoring
outlives the works program that created the obligation.
"""

from __future__ import annotations

from solvara import decom_programs as programs
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_bp, require_threshold_bp

SURVEY_KINDS = (
    "soil",
    "water",
    "vegetation",
    "erosion",
    "biodiversity",
    "contamination",
    "final",
)
SURVEY_STATUSES = ("recorded", "verified", "void")
SURVEY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_SELECT = (
    "SELECT decom_surveys.*, decom_programs.code AS program_code,"
    " decom_programs.status AS program_status FROM decom_surveys"
    " JOIN decom_programs ON decom_programs.id = decom_surveys.program_id"
)
_SPEC: entity.Spec = (
    "code",
    ("program", "program_code"),
    "program_status",
    "kind",
    "surveyed_on",
    "score_bp",
    entity.bp_field("score_percent", "score_bp"),
    "threshold_bp",
    entity.bp_field("threshold_percent", "threshold_bp"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
survey_row = entity.row_lookup(
    _SELECT, "decom_surveys", "restoration survey", "decom_survey_not_found"
)


def present_survey(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    passed = int(row["score_bp"]) >= int(row["threshold_bp"])
    presented["passed"] = passed
    presented["result"] = "pass" if passed else "fail"
    return presented


get_survey = entity.derived_presenter(survey_row, present_survey)
list_surveys = entity.presenting_lister(
    "list_surveys",
    _SELECT,
    _SPEC,
    "decom_surveys.surveyed_on, decom_surveys.code",
    (
        ("program_code", "decom_programs.code", validate.optional_code),
        ("status", "decom_surveys.status", validate.choice_filter(SURVEY_STATUSES, "status")),
        ("kind", "decom_surveys.kind", validate.choice_filter(SURVEY_KINDS, "kind")),
    ),
    get_survey,
)


def add_survey(
    store: Store,
    actor: str,
    *,
    code: str,
    program_code: str,
    kind: str,
    surveyed_on: str,
    score_bp: int,
    threshold_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, SURVEY_KINDS, "kind")
    surveyed = parse_day(surveyed_on, "surveyed_on").isoformat()
    require_bp(score_bp, "score")
    require_threshold_bp(threshold_bp)
    note = validate.optional_text(note, "note")
    with store.transaction():
        program = programs.require_program(store, program_code, allow_completed=True)
        return entity.create_row(
            store,
            actor,
            table="decom_surveys",
            label="restoration survey",
            values={
                "code": code,
                "program_id": program["id"],
                "kind": kind,
                "surveyed_on": surveyed,
                "score_bp": score_bp,
                "threshold_bp": threshold_bp,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="decomsurvey.add",
            entity="decom_survey",
            detail=f"{program_code} {kind} {score_bp}bp vs {threshold_bp}bp",
            present_row=lambda s, c: get_survey(s, c),
        )


def set_survey_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SURVEY_STATUSES, "status")
    verified_on = day_or_today(on, "on") if target == "verified" else None
    if on is not None and target != "verified":
        parse_day(on, "on")
    with store.transaction():
        row: Row = survey_row(store, code)

        def guard() -> None:
            if target == "verified":
                entity.require_second_person(
                    row["created_by"],
                    actor,
                    "the person who recorded the survey cannot verify it",
                )
                if str(verified_on) < str(row["surveyed_on"]):
                    raise errors.ValidationError(
                        "verification date precedes surveyed_on",
                        code="decom_verified_before_survey",
                    )

        extra: dict[str, object] = {}
        if target == "verified":
            extra = {"verified_by": actor, "verified_on": verified_on}
        entity.apply_status_change(
            store,
            actor,
            table="decom_surveys",
            label="restoration survey",
            row=row,
            target=target,
            transitions=SURVEY_TRANSITIONS,
            audit_action="decomsurvey.status",
            entity="decom_survey",
            guard=guard,
            extra=extra,
        )
        return get_survey(store, code)
