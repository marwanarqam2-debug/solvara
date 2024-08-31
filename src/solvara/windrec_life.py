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

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive
from solvara.windrec_blades import blade_row, design_end_on, require_live_blade

LEP_PRODUCTS = ("tape", "coating", "shell", "paint", "film")
LEP_STATUSES = ("applied", "verified", "removed", "void")
LEP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "applied": ("verified", "void"),
    "verified": ("removed",),
    "removed": (),
    "void": (),
}
ASSESSMENT_METHODS = ("load_analysis", "inspection_review", "aeroelastic", "combined")
RECOMMENDATIONS = ("extend", "monitor", "repair", "retire", "repower")
ASSESSMENT_STATUSES = ("draft", "confirmed", "locked", "void")
ASSESSMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("locked",),
    "locked": (),
    "void": (),
}

_LEP_SELECT = (
    "SELECT wr_lep.*, wr_blades.code AS blade_code,"
    " wr_blades.length_milli_m AS blade_length_milli_m,"
    " assets.code AS asset_code FROM wr_lep"
    " JOIN wr_blades ON wr_blades.id = wr_lep.blade_id"
    " JOIN assets ON assets.id = wr_blades.asset_id"
)
_LEP_SPEC: entity.Spec = (
    "code",
    ("blade", "blade_code"),
    ("asset", "asset_code"),
    "product",
    "applied_on",
    "coverage_milli_m",
    entity.milli_field("coverage_m", "coverage_milli_m"),
    "thickness_milli_mm",
    entity.milli_field("thickness_mm", "thickness_milli_mm"),
    "warranty_months",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
lep_row = entity.row_lookup(_LEP_SELECT, "wr_lep", "leading-edge protection")


def present_lep(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LEP_SPEC)
    presented["coverage_bp"] = ratio_bp(
        int(row["coverage_milli_m"]), int(row["blade_length_milli_m"])
    )
    presented["warranty_ends_on"] = add_months(
        parse_day(str(row["applied_on"]), "applied_on"),
        int(row["warranty_months"]),
    ).isoformat()
    return presented


get_lep = entity.derived_presenter(lep_row, present_lep)
list_lep = entity.presenting_lister(
    "list_lep",
    _LEP_SELECT,
    _LEP_SPEC,
    "wr_lep.applied_on, wr_lep.code",
    (
        ("blade_code", "wr_blades.code", validate.optional_code),
        ("product", "wr_lep.product", validate.choice_filter(LEP_PRODUCTS, "product")),
        ("status", "wr_lep.status", validate.choice_filter(LEP_STATUSES, "status")),
    ),
    get_lep,
)


def add_lep(
    store: Store,
    actor: str,
    *,
    code: str,
    blade_code: str,
    product: str,
    applied_on: str,
    coverage_milli_m: int,
    thickness_milli_mm: int,
    warranty_months: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    product = validate.require_choice(product, LEP_PRODUCTS, "product")
    applied = parse_day(applied_on, "applied_on").isoformat()
    require_positive(coverage_milli_m, "coverage")
    require_positive(thickness_milli_mm, "thickness")
    if not 0 <= warranty_months <= 240:
        raise errors.ValidationError(
            "warranty_months must be between 0 and 240",
            code="warranty_months_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        blade = require_live_blade(store, blade_code)
        if coverage_milli_m > int(blade["length_milli_m"]):
            raise errors.ValidationError(
                f"LEP coverage {coverage_milli_m} milli-m runs past the"
                f" blade tip ({blade['length_milli_m']} milli-m);"
                " refused, not clamped",
                code="lep_past_tip",
            )
        if applied < str(blade["installed_on"]):
            raise errors.ValidationError(
                "applied_on precedes blade installation",
                code="lep_before_install",
            )
        clash = store.fetch_one(
            "SELECT code FROM wr_lep WHERE blade_id = ?"
            " AND status IN ('applied','verified')",
            (blade["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"blade {blade_code} already has live LEP {clash['code']};"
                " remove it before applying another",
                code="lep_already_live",
            )
        return entity.create_row(
            store,
            actor,
            table="wr_lep",
            label="leading-edge protection",
            values={
                "code": code,
                "blade_id": blade["id"],
                "product": product,
                "applied_on": applied,
                "coverage_milli_m": coverage_milli_m,
                "thickness_milli_mm": thickness_milli_mm,
                "warranty_months": warranty_months,
                "status": "applied",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="bladelep.add",
            entity="blade_lep",
            detail=f"{product} on {blade_code}",
            present_row=lambda s, c: get_lep(s, c),
        )


def set_lep_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LEP_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = lep_row(store, code)
        entity.check_transition(
            "leading-edge protection", code, str(row["status"]), target, LEP_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "leading-edge protection",
                code,
                "applied by",
                "verify it",
            )
            if day < str(row["applied_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes applied_on {row['applied_on']}",
                    code="verified_before_applied",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="wr_lep",
            label="leading-edge protection",
            row=row,
            target=target,
            transitions=LEP_TRANSITIONS,
            audit_action="bladelep.status",
            entity="blade_lep",
            extra=extra,
        )
        return get_lep(store, code)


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
    presented["extended_end_on"] = add_months(
        parse_day(design_end, "design_end_on"),
        int(row["extension_tenths_years"]) * 12 // 10,
    ).isoformat()
    presented["assessed_end_on"] = add_months(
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
    recommendation = validate.require_choice(
        recommendation, RECOMMENDATIONS, "recommendation"
    )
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
            "extension years exceed the remaining life assessed;"
            " refused, not clamped",
            code="extension_past_remaining",
        )
    if recommendation == "extend" and remaining_tenths_years == 0:
        raise errors.ValidationError(
            "no remaining life to extend", code="no_remaining_life"
        )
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


def set_assessment_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ASSESSMENT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = assessment_row(store, code)
        entity.check_transition(
            "life-extension assessment",
            code,
            str(row["status"]),
            target,
            ASSESSMENT_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "life-extension assessment",
                code,
                "assessed by",
                "confirm it",
            )
            if day < str(row["assessed_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes assessed_on {row['assessed_on']}",
                    code="confirmed_before_assessed",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="wr_life_assessments",
            label="life-extension assessment",
            row=row,
            target=target,
            transitions=ASSESSMENT_TRANSITIONS,
            audit_action="bladelife.status",
            entity="blade_life_assessment",
            extra=extra,
        )
        return get_assessment(store, code)
