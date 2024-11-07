"""Battery fire insurance inspections.

Split from ``bessfire_response`` at the insurance seam: drills and
incident investigations stay there; insurance inspections — scored
against the enclosure, findings counted with critical never past
total, verified second-person, next inspection derived twelve
months out and a score below the insurable floor flagged, not
edited — live here and are re-exported from ``bessfire_response``
so existing callers keep one import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.bessfire_detection import RECORD_STATUSES, RECORD_TRANSITIONS
from solvara.bessfire_enclosures import require_live_enclosure
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import add_months, day_or_today, parse_day
from solvara.units import require_non_negative

# Below this score an insurer will not renew without remediation.
INSURABLE_FLOOR_BP = 6000

_INSURANCE_SELECT = (
    "SELECT bf_insurance_inspections.*,"
    " bf_enclosures.code AS enclosure_code FROM bf_insurance_inspections"
    " JOIN bf_enclosures"
    " ON bf_enclosures.id = bf_insurance_inspections.enclosure_id"
)


_INSURANCE_SPEC: entity.Spec = (
    "code",
    ("enclosure", "enclosure_code"),
    "insurer",
    "inspected_on",
    "score_bp",
    entity.bp_field("score_percent", "score_bp"),
    "findings_count",
    "critical_count",
    "premium_cents",
    entity.cents_field("premium_usd", "premium_cents"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
insurance_row = entity.row_lookup(
    _INSURANCE_SELECT, "bf_insurance_inspections", "insurance inspection"
)


def present_insurance(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _INSURANCE_SPEC)
    presented["next_due_on"] = add_months(parse_day(str(row["inspected_on"])), 12).isoformat()
    presented["below_insurable_floor"] = int(row["score_bp"]) < INSURABLE_FLOOR_BP
    return presented


get_insurance = entity.derived_presenter(insurance_row, present_insurance)
list_insurance = entity.presenting_lister(
    "list_insurance",
    _INSURANCE_SELECT,
    _INSURANCE_SPEC,
    "bf_insurance_inspections.inspected_on, bf_insurance_inspections.code",
    (
        ("enclosure_code", "bf_enclosures.code", validate.optional_code),
        (
            "status",
            "bf_insurance_inspections.status",
            validate.choice_filter(RECORD_STATUSES, "status"),
        ),
    ),
    get_insurance,
)


def add_insurance(
    store: Store,
    actor: str,
    *,
    code: str,
    enclosure_code: str,
    insurer: str,
    inspected_on: str,
    score_bp: int,
    findings_count: int,
    critical_count: int,
    premium_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    insurer = validate.require_name(insurer, "insurer")
    day = parse_day(inspected_on, "inspected_on").isoformat()
    if not 0 <= score_bp <= 10000:
        raise errors.ValidationError(
            "score must be between 0% and 100%; refused, not clamped",
            code="score_out_of_range",
        )
    require_non_negative(findings_count, "findings_count")
    require_non_negative(critical_count, "critical_count")
    if critical_count > findings_count:
        raise errors.ValidationError(
            "critical findings cannot exceed total findings",
            code="critical_past_findings",
        )
    require_non_negative(premium_cents, "premium")
    note = validate.optional_text(note, "note")
    with store.transaction():
        enclosure = require_live_enclosure(store, enclosure_code)
        if day < str(enclosure["commissioned_on"]):
            raise errors.ValidationError(
                f"inspected_on {day} precedes enclosure commissioning"
                f" {enclosure['commissioned_on']}",
                code="inspected_before_commissioning",
            )
        clash = store.fetch_one(
            "SELECT code FROM bf_insurance_inspections WHERE enclosure_id = ?"
            " AND insurer = ? AND inspected_on = ? AND status != 'void'"
            " ORDER BY code LIMIT 1",
            (enclosure["id"], insurer, day),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"{insurer} already inspected enclosure {enclosure_code}"
                f" on {day} ({clash['code']})",
                code="insurance_inspection_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="bf_insurance_inspections",
            label="insurance inspection",
            values={
                "code": code,
                "enclosure_id": enclosure["id"],
                "insurer": insurer,
                "inspected_on": day,
                "score_bp": score_bp,
                "findings_count": findings_count,
                "critical_count": critical_count,
                "premium_cents": premium_cents,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="bfinsurance.add",
            entity="bf_insurance_inspection",
            detail=f"{insurer} on {enclosure_code}",
            present_row=lambda s, c: get_insurance(s, c),
        )


_INSURANCE_DECISION = entity.DatedDecision(
    anchor_column="inspected_on",
    audit_action="bfinsurance.status",
    before_code="verified_before_inspected",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="bf_insurance_inspection",
    label="insurance inspection",
    message=(
        "insurance inspection {code} was recorded by {actor};" " a second person must verify it"
    ),
    on_column="verified_on",
    table="bf_insurance_inspections",
    transitions=RECORD_TRANSITIONS,
)


def set_insurance_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, RECORD_STATUSES, "status")
    day_or_today(on, "on")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=insurance_row,
        get_one=get_insurance,
        code=code,
        target=target,
        on=on,
        decision=_INSURANCE_DECISION,
    )
