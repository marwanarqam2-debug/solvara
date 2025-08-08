"""Brine assays: the chemistry that decides extraction economics.

An assay samples one field's brine on one day: lithium grade
against the magnesium, calcium, silica and boron that compete
with it or scale the plant. The magnesium-to-lithium ratio is
the classic brine quality figure -- a high ratio makes selective
extraction harder and costlier -- so it derives from the stored
concentrations, alongside a plain grade class. Assays may be
taken from commissioning onward, never before the field was
commissioned, and verification is second-person: only a verified
assay counts as current chemistry in the report, so an unverified
lab result never flatters a field.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import glith_fields as fields
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, require_non_negative, require_positive

METHODS = ("icp_ms", "icp_oes", "aas", "titration")
ASSAY_STATUSES = ("recorded", "verified", "void")
ASSAY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
# Magnesium-to-lithium ratio (milli) above which selective
# extraction is treated as difficult in the report.
MG_LI_DIFFICULT_MILLI = 6000

_SELECT = (
    "SELECT glith_assays.*, glith_fields.code AS field_code,"
    " glith_fields.feed_grade_mg_l AS design_grade_mg_l"
    " FROM glith_assays"
    " JOIN glith_fields ON glith_fields.id = glith_assays.field_id"
)
_SPEC: entity.Spec = (
    "code",
    ("field", "field_code"),
    "sampled_on",
    "lithium_mg_l",
    "magnesium_mg_l",
    "calcium_mg_l",
    "silica_mg_l",
    "boron_mg_l",
    "method",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
assay_row = entity.row_lookup(
    _SELECT, "glith_assays", "brine assay", "glith_assay_not_found"
)


def grade_class(lithium_mg_l: int) -> str:
    if lithium_mg_l >= 400:
        return "high"
    if lithium_mg_l >= 150:
        return "medium"
    return "low"


def present_assay(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    lithium = int(row["lithium_mg_l"])
    presented["mg_li_ratio_milli"] = half_up_div(
        int(row["magnesium_mg_l"]) * 1000, lithium
    )
    presented["ca_li_ratio_milli"] = half_up_div(
        int(row["calcium_mg_l"]) * 1000, lithium
    )
    presented["grade_class"] = grade_class(lithium)
    presented["design_grade_mg_l"] = int(row["design_grade_mg_l"])
    presented["grade_vs_design_bp"] = half_up_div(
        lithium * 10000, int(row["design_grade_mg_l"])
    )
    presented["difficult_chemistry"] = (
        int(presented["mg_li_ratio_milli"]) > MG_LI_DIFFICULT_MILLI
    )
    return presented


get_assay = entity.derived_presenter(assay_row, present_assay)
list_assays = entity.presenting_lister(
    "list_assays",
    _SELECT,
    _SPEC,
    "glith_assays.sampled_on, glith_assays.code",
    (
        ("field_code", "glith_fields.code", validate.optional_code),
        (
            "status",
            "glith_assays.status",
            validate.choice_filter(ASSAY_STATUSES, "status"),
        ),
        ("method", "glith_assays.method", validate.choice_filter(METHODS, "method")),
    ),
    get_assay,
)


def add_assay(
    store: Store,
    actor: str,
    *,
    code: str,
    field_code: str,
    sampled_on: str,
    lithium_mg_l: int,
    magnesium_mg_l: int,
    calcium_mg_l: int,
    silica_mg_l: int,
    boron_mg_l: int,
    method: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    sampled = parse_day(sampled_on, "sampled_on").isoformat()
    require_positive(lithium_mg_l, "lithium_grade")
    require_non_negative(magnesium_mg_l, "magnesium")
    require_non_negative(calcium_mg_l, "calcium")
    require_non_negative(silica_mg_l, "silica")
    require_non_negative(boron_mg_l, "boron")
    method = validate.require_choice(method, METHODS, "method")
    note = validate.optional_text(note, "note")
    with store.transaction():
        field = fields.require_field(store, field_code)
        if field["status"] == "planned":
            raise errors.ConflictError(
                f"brine field {field_code} is planned;"
                " assays need a field at least commissioning",
                code="glith_field_not_commissioning",
            )
        if field["commissioned_on"] is not None and sampled < str(
            field["commissioned_on"]
        ):
            raise errors.ValidationError(
                "sampled_on precedes the field commissioned_on date",
                code="glith_sampled_before_commissioning",
            )
        return entity.create_row(
            store,
            actor,
            table="glith_assays",
            label="brine assay",
            values={
                "code": code,
                "field_id": field["id"],
                "sampled_on": sampled,
                "lithium_mg_l": lithium_mg_l,
                "magnesium_mg_l": magnesium_mg_l,
                "calcium_mg_l": calcium_mg_l,
                "silica_mg_l": silica_mg_l,
                "boron_mg_l": boron_mg_l,
                "method": method,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="glithassay.add",
            entity="glith_assay",
            detail=f"{field_code} Li {lithium_mg_l}mg/L Mg {magnesium_mg_l}mg/L",
            present_row=lambda s, c: get_assay(s, c),
        )


_ASSAY_DECISION = entity.DatedDecision(
    anchor_column="sampled_on",
    audit_action="glithassay.status",
    before_code="glith_verified_before_sampling",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="glith_assay",
    label="brine assay",
    message="brine assay {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="glith_assays",
    transitions=ASSAY_TRANSITIONS,
)


def set_assay_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ASSAY_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=assay_row,
        get_one=get_assay,
        code=code,
        target=target,
        on=on,
        decision=_ASSAY_DECISION,
    )
