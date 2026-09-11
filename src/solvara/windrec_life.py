"""Leading-edge protection and life-extension assessments.

LEP (tape, coating, shell, paint, film) covers a stated length of
the leading edge from the root; coverage past the blade tip is
refused, one verified protection per blade at a time, and the
warranty end derives from application plus warranty months.
A life-extension assessment states remaining life, confidence and
a recommendation; only an ``extend`` recommendation carries
extension years, never more than the remaining life assessed, and
confirmation is second-person. The extended end date derives from
the blade's design end plus the extension, in presentation.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.entity_decisions import DatedDecision, dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_non_negative
from solvara.validity import horizon_months
from solvara.windrec_blades import blade_row, design_end_on, require_live_blade

from solvara.windrec_life_records import (
    LEP_PRODUCTS as LEP_PRODUCTS,
    LEP_STATUSES as LEP_STATUSES,
    LEP_TRANSITIONS as LEP_TRANSITIONS,
    ASSESSMENT_METHODS as ASSESSMENT_METHODS,
    RECOMMENDATIONS as RECOMMENDATIONS,
    ASSESSMENT_STATUSES as ASSESSMENT_STATUSES,
    ASSESSMENT_TRANSITIONS as ASSESSMENT_TRANSITIONS,
    _LEP_SELECT as _LEP_SELECT,
    _LEP_SPEC as _LEP_SPEC,
    lep_row as lep_row,
    present_lep as present_lep,
    get_lep as get_lep,
    list_lep as list_lep,
    add_lep as add_lep,
)


_LEP_DECISION = DatedDecision(
    anchor_column="applied_on",
    audit_action="bladelep.status",
    before_code="verified_before_applied",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="blade_lep",
    label="leading edge protection",
    message="leading edge protection {code} was applied by {actor}; a second person must verify it",
    on_column="verified_on",
    table="wr_lep",
    transitions=LEP_TRANSITIONS,
)


set_lep_status = dated_status_setter(
    LEP_STATUSES, lookup=lep_row, get_one=get_lep, decision=_LEP_DECISION
)


_ASSESSMENT_SELECT = (
    "SELECT wr_life_assessments.*, wr_blades.code AS blade_code,"
    " wr_blades.installed_on AS blade_installed_on,"
    " wr_blades.design_life_years AS blade_design_life_years,"
    " assets.code AS asset_code, sites.code AS site_code"
    " FROM wr_life_assessments"
    " JOIN wr_blades ON wr_blades.id = wr_life_assessments.blade_id"
    " JOIN assets ON assets.id = wr_blades.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_ASSESSMENT_SPEC: entity.Spec = (
    "code",
    ("blade", "blade_code"),
    ("asset", "asset_code"),
    ("site", "site_code"),
    "assessed_on",
    "method",
    "remaining_tenths_years",
    entity.tenths_field("remaining_years", "remaining_tenths_years"),
    "extension_tenths_years",
    entity.tenths_field("extension_years", "extension_tenths_years"),
    "confidence_bp",
    entity.bp_field("confidence_percent", "confidence_bp"),
    "recommendation",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
assessment_row = entity.row_lookup(
    _ASSESSMENT_SELECT, "wr_life_assessments", "life-extension assessment"
)


def present_assessment(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ASSESSMENT_SPEC)
    blade = blade_row(store, str(row["blade_code"]))
    design_end = design_end_on(blade)
    presented["design_end_on"] = design_end
    presented["extended_end_on"] = horizon_months(
        parse_day(design_end, "design_end_on"), int(row["extension_tenths_years"]) * 12 // 10
    ).isoformat()
    presented["assessed_end_on"] = horizon_months(
        parse_day(str(row["assessed_on"]), "assessed_on"),
        int(row["remaining_tenths_years"]) * 12 // 10,
    ).isoformat()
    return presented


get_assessment = entity.derived_presenter(assessment_row, present_assessment)
list_assessments = entity.presenting_lister(
    "list_assessments",
    _ASSESSMENT_SELECT,
    _ASSESSMENT_SPEC,
    "wr_life_assessments.assessed_on, wr_life_assessments.code",
    (
        ("blade_code", "wr_blades.code", validate.optional_code),
        (
            "recommendation",
            "wr_life_assessments.recommendation",
            validate.choice_filter(RECOMMENDATIONS, "recommendation"),
        ),
        (
            "status",
            "wr_life_assessments.status",
            validate.choice_filter(ASSESSMENT_STATUSES, "status"),
        ),
    ),
    get_assessment,
)


def add_assessment(
    store: Store,
    actor: str,
    *,
    code: str,
    blade_code: str,
    assessed_on: str,
    method: str,
    remaining_tenths_years: int,
    extension_tenths_years: int,
    confidence_bp: int,
    recommendation: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, ASSESSMENT_METHODS, "method")
    recommendation = validate.require_choice(recommendation, RECOMMENDATIONS, "recommendation")
    assessed = parse_day(assessed_on, "assessed_on").isoformat()
    require_non_negative(remaining_tenths_years, "remaining_years")
    require_non_negative(extension_tenths_years, "extension_years")
    if not 1 <= confidence_bp <= 10000:
        raise errors.ValidationError(
            "confidence must be between 0.01% and 100%",
            code="confidence_out_of_range",
        )
    if recommendation == "extend" and extension_tenths_years == 0:
        raise errors.ValidationError(
            "an extend recommendation needs extension years above zero",
            code="extension_required",
        )
    if recommendation != "extend" and extension_tenths_years > 0:
        raise errors.ValidationError(
            f"a {recommendation} recommendation carries no extension years",
            code="extension_not_allowed",
        )
    if extension_tenths_years > remaining_tenths_years:
        raise errors.ValidationError(
            "extension years exceed the remaining life assessed;" " refused, not clamped",
            code="extension_past_remaining",
        )
    if recommendation == "extend" and remaining_tenths_years == 0:
        raise errors.ValidationError("no remaining life to extend", code="no_remaining_life")
    note = validate.optional_text(note, "note")
    with store.transaction():
        blade = require_live_blade(store, blade_code)
        if assessed < str(blade["installed_on"]):
            raise errors.ValidationError(
                "assessed_on precedes blade installation",
                code="assessed_before_install",
            )
        serious = store.fetch_one(
            "SELECT code FROM wr_damage WHERE blade_id = ?"
            " AND status != 'closed' AND severity = 'critical'"
            " ORDER BY code LIMIT 1",
            (blade["id"],),
        )
        if recommendation == "extend" and serious is not None:
            raise errors.ConflictError(
                f"blade {blade_code} has open critical damage"
                f" {serious['code']}; life is not extended over it",
                code="extend_over_critical_damage",
            )
        return entity.create_row(
            store,
            actor,
            table="wr_life_assessments",
            label="life-extension assessment",
            values={
                "code": code,
                "blade_id": blade["id"],
                "assessed_on": assessed,
                "method": method,
                "remaining_tenths_years": remaining_tenths_years,
                "extension_tenths_years": extension_tenths_years,
                "confidence_bp": confidence_bp,
                "recommendation": recommendation,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="bladelife.add",
            entity="blade_life_assessment",
            detail=f"{recommendation} for {blade_code}",
            present_row=lambda s, c: get_assessment(s, c),
        )


_ASSESSMENT_DECISION = DatedDecision(
    anchor_column="assessed_on",
    audit_action="bladelife.status",
    before_code="confirmed_before_assessed",
    by_column="confirmed_by",
    date_label="confirmed_on",
    decisive="confirmed",
    entity="blade_life_assessment",
    label="life-extension assessment",
    message="life-extension assessment {code} was assessed by {actor};"
    " a second person must confirm it",
    on_column="confirmed_on",
    table="wr_life_assessments",
    transitions=ASSESSMENT_TRANSITIONS,
)


set_assessment_status = dated_status_setter(
    ASSESSMENT_STATUSES,
    lookup=assessment_row,
    get_one=get_assessment,
    decision=_ASSESSMENT_DECISION,
)
