"""Scour surveys: what the seabed actually did since last visit.

A survey is one measured visit to one foundation -- multibeam
echo-sounder, ROV, diver or fixed sonar -- recording the
deepest scour pit, how far the pit extends from the structure,
any pile length left exposed by the erosion and how much of
the protection layer still covers the bed. Severity is derived
against the foundation's design scour allowance: a pit inside
half the allowance is stable, past it the foundation is on
watch, past the allowance itself it needs action, and past
one-and-a-half allowances it is critical. Coverage grades the
protection layer the same way, and extent is judged against
the protection radius the layer was meant to cover. One live
survey per foundation, kind and day, so the same visit cannot
be entered twice and averaged into comfort. Verification is
second-person; a recorded survey may be voided, a verified
one may not simply vanish.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ofs_foundations as foundations
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

SURVEY_KINDS = ("multibeam", "rov", "diver", "sonar")
SURVEY_STATUSES = ("recorded", "verified", "void")
SURVEY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
SEVERITY_GRADES = ("stable", "watch", "action", "critical")
COVERAGE_GRADES = ("sound", "thinning", "patchy", "failed")

_SELECT = (
    "SELECT ofs_surveys.*, ofs_foundations.code AS foundation_code,"
    " ofs_foundations.kind AS foundation_kind,"
    " ofs_foundations.design_scour_milli_m AS design_scour_milli_m,"
    " ofs_foundations.protection_radius_milli_m"
    "   AS protection_radius_milli_m,"
    " sites.code AS site_code"
    " FROM ofs_surveys"
    " JOIN ofs_foundations"
    "   ON ofs_foundations.id = ofs_surveys.foundation_id"
    " JOIN sites ON sites.id = ofs_foundations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("foundation", "foundation_code"),
    ("site", "site_code"),
    "foundation_kind",
    "kind",
    "status",
    "surveyed_on",
    "max_scour_milli_m",
    entity.milli_field("max_scour_m", "max_scour_milli_m"),
    "scour_extent_milli_m",
    entity.milli_field("scour_extent_m", "scour_extent_milli_m"),
    "exposed_milli_m",
    entity.milli_field("exposed_m", "exposed_milli_m"),
    "coverage_bp",
    "design_scour_milli_m",
    "protection_radius_milli_m",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
survey_row = entity.row_lookup(
    _SELECT, "ofs_surveys", "scour survey", "ofs_survey_not_found"
)


def scour_ratio_bp(max_scour_milli_m: int, design_scour_milli_m: int) -> int | None:
    """Measured pit as a share of the design allowance, bp."""
    return ratio_bp(max_scour_milli_m, design_scour_milli_m)


def severity_grade(max_scour_milli_m: int, design_scour_milli_m: int) -> str:
    """Severity band from pit depth against the allowance.

    Stable inside half the allowance, watch to the allowance,
    action to one-and-a-half allowances, critical beyond.
    Integer compares keep every band edge exact.
    """
    if max_scour_milli_m * 2 <= design_scour_milli_m:
        return "stable"
    if max_scour_milli_m <= design_scour_milli_m:
        return "watch"
    if max_scour_milli_m * 2 <= design_scour_milli_m * 3:
        return "action"
    return "critical"


def coverage_grade(coverage_bp: int) -> str:
    """Protection-layer condition from remaining coverage, bp."""
    if coverage_bp >= 9_000:
        return "sound"
    if coverage_bp >= 7_500:
        return "thinning"
    if coverage_bp >= 5_000:
        return "patchy"
    return "failed"


def extent_ratio_bp(
    scour_extent_milli_m: int, protection_radius_milli_m: int
) -> int | None:
    """Pit extent as a share of the protection radius, bp."""
    return ratio_bp(scour_extent_milli_m, protection_radius_milli_m)


def exposed_share_bp(exposed_milli_m: int, max_scour_milli_m: int) -> int | None:
    """Exposed pile as a share of pit depth, bp; None if no pit."""
    if max_scour_milli_m == 0:
        return None
    return ratio_bp(exposed_milli_m, max_scour_milli_m)


def remaining_allowance_milli_m(
    max_scour_milli_m: int, design_scour_milli_m: int
) -> int:
    """Allowance left before the design case is spent; may go negative."""
    return design_scour_milli_m - max_scour_milli_m


def survey_age_grade(age_days: int) -> str:
    """Freshness band for a survey age in days."""
    if age_days <= 180:
        return "current"
    if age_days <= 365:
        return "ageing"
    if age_days <= 730:
        return "stale"
    return "overdue"


def present_survey(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["scour_ratio_bp"] = scour_ratio_bp(
        int(row["max_scour_milli_m"]), int(row["design_scour_milli_m"])
    )
    presented["severity"] = severity_grade(
        int(row["max_scour_milli_m"]), int(row["design_scour_milli_m"])
    )
    presented["coverage_grade"] = coverage_grade(int(row["coverage_bp"]))
    presented["extent_ratio_bp"] = extent_ratio_bp(
        int(row["scour_extent_milli_m"]),
        int(row["protection_radius_milli_m"]),
    )
    presented["exposed_share_bp"] = exposed_share_bp(
        int(row["exposed_milli_m"]), int(row["max_scour_milli_m"])
    )
    presented["remaining_allowance_milli_m"] = remaining_allowance_milli_m(
        int(row["max_scour_milli_m"]), int(row["design_scour_milli_m"])
    )
    return presented


get_survey = entity.derived_presenter(survey_row, present_survey)
list_surveys = entity.presenting_lister(
    "list_surveys",
    _SELECT,
    _SPEC,
    "ofs_surveys.surveyed_on, ofs_surveys.code",
    (
        ("foundation_code", "ofs_foundations.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "kind",
            "ofs_surveys.kind",
            validate.choice_filter(SURVEY_KINDS, "kind"),
        ),
        (
            "status",
            "ofs_surveys.status",
            validate.choice_filter(SURVEY_STATUSES, "status"),
        ),
    ),
    get_survey,
)


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"ofs_{label}_out_of_range",
        )


def add_survey(
    store: Store,
    actor: str,
    *,
    code: str,
    foundation_code: str,
    kind: str,
    surveyed_on: str,
    max_scour_milli_m: int,
    scour_extent_milli_m: int,
    exposed_milli_m: int,
    coverage_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, SURVEY_KINDS, "kind")
    surveyed = parse_day(surveyed_on, "surveyed_on").isoformat()
    _require_range("max_scour_milli_m", max_scour_milli_m, 0, 12_000)
    _require_range("scour_extent_milli_m", scour_extent_milli_m, 0, 80_000)
    _require_range("exposed_milli_m", exposed_milli_m, 0, 12_000)
    _require_range("coverage_bp", coverage_bp, 0, 10_000)
    if exposed_milli_m > max_scour_milli_m:
        raise errors.ValidationError(
            "exposed_milli_m cannot exceed max_scour_milli_m;"
            " the pile cannot stand proud of a shallower pit",
            code="ofs_survey_exposed_above_pit",
        )
    if (max_scour_milli_m == 0) != (scour_extent_milli_m == 0):
        raise errors.ValidationError(
            "a scour pit has both depth and extent, or neither;"
            " max_scour_milli_m and scour_extent_milli_m"
            " must agree on zero",
            code="ofs_survey_pit_shape",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        foundation = foundations.require_open_foundation(store, foundation_code)
        if surveyed < str(foundation["installed_on"]):
            raise errors.ValidationError(
                f"surveyed_on {surveyed} precedes the foundation's"
                f" installed_on {foundation['installed_on']}",
                code="ofs_survey_before_installed",
            )
        if foundation["kind"] == "gravity" and exposed_milli_m != 0:
            raise errors.ValidationError(
                "a gravity base has no pile to expose;"
                " exposed_milli_m must be 0",
                code="ofs_survey_gravity_exposed",
            )
        clash = store.fetch_one(
            "SELECT code FROM ofs_surveys WHERE foundation_id = ?"
            " AND kind = ? AND surveyed_on = ?"
            " AND status <> 'void'",
            (foundation["id"], kind, surveyed),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"foundation {foundation_code} already has live"
                f" {kind} survey {clash['code']} on {surveyed}",
                code="ofs_survey_duplicate_visit",
            )
        return entity.create_row(
            store,
            actor,
            table="ofs_surveys",
            label="scour survey",
            values={
                "code": code,
                "foundation_id": foundation["id"],
                "kind": kind,
                "status": "recorded",
                "surveyed_on": surveyed,
                "max_scour_milli_m": max_scour_milli_m,
                "scour_extent_milli_m": scour_extent_milli_m,
                "exposed_milli_m": exposed_milli_m,
                "coverage_bp": coverage_bp,
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ofssurvey.add",
            entity="ofs_survey",
            detail=f"{foundation_code} {kind} {surveyed}",
            present_row=lambda s, c: get_survey(s, c),
        )


def set_survey_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SURVEY_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = survey_row(store, code)
        entity.check_transition(
            "scour survey", code, str(row["status"]), target, SURVEY_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "scour survey",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["surveyed_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes surveyed_on"
                    f" {row['surveyed_on']}",
                    code="ofs_survey_verified_before_surveyed",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ofs_surveys",
            label="scour survey",
            row=row,
            target=target,
            transitions=SURVEY_TRANSITIONS,
            audit_action="ofssurvey.status",
            entity="ofs_survey",
            extra=extra,
        )
        return get_survey(store, code)
