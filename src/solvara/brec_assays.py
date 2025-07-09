"""Element assays: theoretical content against recovered metal.

An assay states, for one element in one processing lot, how much
the battery theoretically held and how much was recovered at a
measured purity by a named analytical method. The element must be
plausible for the passport chemistry -- an LFP pack yields no
cobalt, a lead-acid pack no lithium -- theoretical content may not
exceed the lot input, recovered mass may not exceed the lot output
or the theoretical content, and one live assay per element per lot
keeps yields from being double-counted. Verification is
second-person; only verified assays count in the trace report and
let a passport close. Recovery rate, unrecovered mass and
purity-adjusted recovered mass derive from the stored grams.
"""

from __future__ import annotations

from solvara import brec_lots as lots
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_bp, require_non_negative
from solvara.units import require_positive

ELEMENTS = (
    "lithium",
    "nickel",
    "cobalt",
    "manganese",
    "graphite",
    "copper",
    "aluminium",
    "iron",
    "phosphate",
    "lead",
    "titanium",
    "sodium",
)
METHODS = ("icp_ms", "icp_oes", "xrf", "titration", "gravimetric")
ASSAY_STATUSES = ("recorded", "verified", "void")
ASSAY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
CHEMISTRY_ELEMENTS: dict[str, tuple[str, ...]] = {
    "lfp": ("lithium", "iron", "phosphate", "graphite", "copper", "aluminium"),
    "nmc": (
        "lithium",
        "nickel",
        "cobalt",
        "manganese",
        "graphite",
        "copper",
        "aluminium",
    ),
    "nca": ("lithium", "nickel", "cobalt", "aluminium", "graphite", "copper"),
    "lmo": ("lithium", "manganese", "graphite", "copper", "aluminium"),
    "lto": ("lithium", "titanium", "graphite", "copper", "aluminium"),
    "lead_acid": ("lead",),
    "sodium_ion": (
        "sodium",
        "iron",
        "manganese",
        "graphite",
        "copper",
        "aluminium",
    ),
}

_SELECT = (
    "SELECT brec_assays.*, brec_lots.code AS lot_code,"
    " brec_lots.process AS process,"
    " brec_lots.input_grams AS lot_input_grams,"
    " brec_lots.output_grams AS lot_output_grams,"
    " brec_passports.code AS passport_code,"
    " brec_passports.chemistry AS chemistry"
    " FROM brec_assays"
    " JOIN brec_lots ON brec_lots.id = brec_assays.lot_id"
    " JOIN brec_passports ON brec_passports.id = brec_lots.passport_id"
)
_SPEC: entity.Spec = (
    "code",
    ("lot", "lot_code"),
    ("passport", "passport_code"),
    "chemistry",
    "process",
    "element",
    "theoretical_grams",
    entity.kg_field("theoretical_kg", "theoretical_grams"),
    "recovered_grams",
    entity.kg_field("recovered_kg", "recovered_grams"),
    "purity_bp",
    entity.bp_field("purity_percent", "purity_bp"),
    "method",
    "sampled_on",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
assay_row = entity.row_lookup(_SELECT, "brec_assays", "element assay", "brec_assay_not_found")


def present_assay(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    theoretical = int(row["theoretical_grams"])
    recovered = int(row["recovered_grams"])
    presented["recovery_bp"] = ratio_bp(recovered, theoretical)
    presented["unrecovered_grams"] = theoretical - recovered
    presented["pure_recovered_grams"] = half_up_div(
        recovered * int(row["purity_bp"]), 10000
    )
    return presented


get_assay = entity.derived_presenter(assay_row, present_assay)
list_assays = entity.presenting_lister(
    "list_assays",
    _SELECT,
    _SPEC,
    "brec_assays.sampled_on, brec_assays.code",
    (
        ("lot_code", "brec_lots.code", validate.optional_code),
        ("status", "brec_assays.status", validate.choice_filter(ASSAY_STATUSES, "status")),
        ("element", "brec_assays.element", validate.choice_filter(ELEMENTS, "element")),
    ),
    get_assay,
)


def add_assay(
    store: Store,
    actor: str,
    *,
    code: str,
    lot_code: str,
    element: str,
    theoretical_grams: int,
    recovered_grams: int,
    purity_bp: int,
    method: str,
    sampled_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    element = validate.require_choice(element, ELEMENTS, "element")
    method = validate.require_choice(method, METHODS, "method")
    require_positive(theoretical_grams, "theoretical_mass")
    require_non_negative(recovered_grams, "recovered_mass")
    require_bp(purity_bp, "purity")
    if recovered_grams > theoretical_grams:
        raise errors.ValidationError(
            "recovered mass exceeds theoretical content",
            code="brec_recovered_above_theoretical",
        )
    sampled = parse_day(sampled_on, "sampled_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        lot = lots.require_lot(store, lot_code)
        chemistry = str(lot["chemistry"])
        if element not in CHEMISTRY_ELEMENTS[chemistry]:
            raise errors.ValidationError(
                f"a {chemistry} battery yields no {element}",
                code="brec_element_not_in_chemistry",
            )
        if theoretical_grams > int(lot["input_grams"]):
            raise errors.ValidationError(
                "theoretical content exceeds the lot input",
                code="brec_theoretical_above_input",
            )
        if recovered_grams > int(lot["output_grams"]):
            raise errors.ValidationError(
                "recovered mass exceeds the lot output",
                code="brec_recovered_above_output",
            )
        if sampled < str(lot["processed_on"]):
            raise errors.ValidationError(
                "sampled_on precedes the lot processed_on date",
                code="brec_sampled_before_processing",
            )
        clash = store.fetch_one(
            "SELECT code FROM brec_assays"
            " WHERE lot_id = ? AND element = ? AND status <> 'void'",
            (lot["id"], element),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"assay {clash['code']} already covers {element} for {lot_code}",
                code="brec_assay_element_taken",
            )
        return entity.create_row(
            store,
            actor,
            table="brec_assays",
            label="element assay",
            values={
                "code": code,
                "lot_id": lot["id"],
                "element": element,
                "theoretical_grams": theoretical_grams,
                "recovered_grams": recovered_grams,
                "purity_bp": purity_bp,
                "method": method,
                "sampled_on": sampled,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="brecassay.add",
            entity="brec_assay",
            detail=f"{lot_code} {element} {recovered_grams}g/{theoretical_grams}g",
            present_row=lambda s, c: get_assay(s, c),
        )


_ASSAY_DECISION = entity.DatedDecision(
    anchor_column="sampled_on",
    audit_action="brecassay.status",
    before_code="brec_verified_before_sampling",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="brec_assay",
    label="element assay",
    message="element assay {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="brec_assays",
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
