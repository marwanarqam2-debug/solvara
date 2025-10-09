"""Repowering compliance assessments against permit limits.

Bigger rotors change the consent envelope: noise at the nearest
dwelling, shadow flicker hours, wake losses inside the new
layout, bird and bat collision risk, and grid-code compliance
each carry a permit limit the modelled or measured figure must
sit against. The result must agree with the figures -- a pass
above the limit or a fail below it is refused, never stored --
and verification is second-person, dated no earlier than the
assessment. One live assessment per kind per day per project,
so a re-run supersedes by voiding, not by quietly duplicating.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import wrp_projects as projects
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

ASSESSMENT_KINDS = ("noise", "shadow_flicker", "wake", "bird_bat", "grid_compliance")
ASSESSMENT_METHODS = ("modelled", "measured")
ASSESSMENT_RESULTS = ("pass", "conditional", "fail")
ASSESSMENT_STATUSES = ("recorded", "verified", "void")
ASSESSMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
# Unit the milli figure counts, per kind.
ASSESSMENT_UNITS = {
    "noise": "dB(A)",
    "shadow_flicker": "h/year",
    "wake": "% loss",
    "bird_bat": "collisions/year",
    "grid_compliance": "% deviation",
}

_SELECT = (
    "SELECT wrp_assessments.*, wrp_projects.code AS project_code,"
    " wrp_projects.status AS project_status, sites.code AS site_code"
    " FROM wrp_assessments"
    " JOIN wrp_projects ON wrp_projects.id = wrp_assessments.project_id"
    " JOIN sites ON sites.id = wrp_projects.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("project", "project_code"),
    ("site", "site_code"),
    "kind",
    "method",
    "limit_milli",
    entity.milli_field("limit", "limit_milli"),
    "measured_milli",
    entity.milli_field("measured", "measured_milli"),
    "result",
    "assessed_on",
    "next_due_on",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
assessment_row = entity.row_lookup(
    _SELECT, "wrp_assessments", "repowering assessment", "wrp_assessment_not_found"
)


def present_assessment(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["unit"] = ASSESSMENT_UNITS[str(row["kind"])]
    presented["headroom_milli"] = int(row["limit_milli"]) - int(row["measured_milli"])
    presented["measured_bp_of_limit"] = ratio_bp(
        int(row["measured_milli"]), int(row["limit_milli"])
    )
    presented["within_limit"] = int(row["measured_milli"]) <= int(row["limit_milli"])
    presented["project_status"] = row["project_status"]
    return presented


get_assessment = entity.derived_presenter(assessment_row, present_assessment)
list_assessments = entity.presenting_lister(
    "list_assessments",
    _SELECT,
    _SPEC,
    "wrp_assessments.assessed_on, wrp_assessments.code",
    (
        ("project_code", "wrp_projects.code", validate.optional_code),
        ("kind", "wrp_assessments.kind", validate.choice_filter(ASSESSMENT_KINDS, "kind")),
        ("method", "wrp_assessments.method", validate.choice_filter(ASSESSMENT_METHODS, "method")),
        ("result", "wrp_assessments.result", validate.choice_filter(ASSESSMENT_RESULTS, "result")),
        ("status", "wrp_assessments.status", validate.choice_filter(ASSESSMENT_STATUSES, "status")),
    ),
    get_assessment,
)


def add_assessment(
    store: Store,
    actor: str,
    *,
    code: str,
    project_code: str,
    kind: str,
    method: str,
    limit_milli: int,
    measured_milli: int,
    result: str,
    assessed_on: str,
    next_due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, ASSESSMENT_KINDS, "kind")
    method = validate.require_choice(method, ASSESSMENT_METHODS, "method")
    result = validate.require_choice(result, ASSESSMENT_RESULTS, "result")
    require_positive(limit_milli, "limit")
    require_non_negative(measured_milli, "measured")
    if result == "pass" and measured_milli > limit_milli:
        raise errors.ValidationError(
            "a pass may not sit above its permit limit",
            code="wrp_assessment_pass_above_limit",
        )
    if result == "fail" and measured_milli <= limit_milli:
        raise errors.ValidationError(
            "a fail must sit above its permit limit",
            code="wrp_assessment_fail_within_limit",
        )
    assessed = parse_day(assessed_on, "assessed_on").isoformat()
    due = parse_day(next_due_on, "next_due_on").isoformat()
    if due <= assessed:
        raise errors.ValidationError(
            "next_due_on must fall after assessed_on", code="wrp_assessment_due_not_after"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        project = projects.require_open_project(store, project_code)
        clash = store.fetch_one(
            "SELECT code FROM wrp_assessments WHERE project_id = ?"
            " AND kind = ? AND assessed_on = ? AND status <> 'void'"
            " ORDER BY code LIMIT 1",
            (project["id"], kind, assessed),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"{kind} assessment {clash['code']} already covers"
                f" {project_code} on {assessed}",
                code="wrp_assessment_duplicate_day",
            )
        return entity.create_row(
            store,
            actor,
            table="wrp_assessments",
            label="repowering assessment",
            values={
                "code": code,
                "project_id": project["id"],
                "kind": kind,
                "method": method,
                "limit_milli": limit_milli,
                "measured_milli": measured_milli,
                "result": result,
                "assessed_on": assessed,
                "next_due_on": due,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="wrpassess.add",
            entity="wrp_assessment",
            detail=f"{kind} {result} {measured_milli}/{limit_milli} in {project_code}",
            present_row=lambda s, c: get_assessment(s, c),
        )


def set_assessment_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ASSESSMENT_STATUSES, "status")
    day = day_or_today(on, "verified_on")
    with store.transaction():
        row = assessment_row(store, code)
        entity.check_transition(
            "repowering assessment",
            code,
            str(row["status"]),
            target,
            ASSESSMENT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "repowering assessment",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["assessed_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes assessed_on {row['assessed_on']}",
                    code="wrp_verified_before_assessment",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="wrp_assessments",
            label="repowering assessment",
            row=row,
            target=target,
            transitions=ASSESSMENT_TRANSITIONS,
            audit_action="wrpassess.status",
            entity="wrp_assessment",
            extra=extra,
        )
        return get_assessment(store, code)
