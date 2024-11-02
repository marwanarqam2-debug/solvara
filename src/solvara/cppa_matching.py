"""Hourly 24/7 CFE matching and additionality evidence.

An hour record pairs the buyer's load with contracted generation
for one clock hour; matched energy is derived as the lesser of the
two, never declared, so surplus generation in one hour cannot
paper over a shortfall in another — that is the whole point of
hourly matching over annual netting. Generation in an hour may
not exceed contracted capacity, and verification is second-person.

Additionality evidence states why the contract causes new clean
capacity: a new-build or repowering project reaching commercial
operation on or after signing, a tenor long enough to finance
against, or financial close after signing. Evidence verifies
second-person before a contract that promises it may activate.
"""

from __future__ import annotations

from solvara import cppa, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, format_instant, parse_day, parse_instant
from solvara.units import ratio_bp, require_non_negative, require_positive

HOUR_STATUSES = entity.RECORDED_VERIFIED_STATUSES
HOUR_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
EVIDENCE_KINDS = ("new_build", "repowering", "tenor", "financial_close", "merchant_tail")
EVIDENCE_STATUSES = HOUR_STATUSES
EVIDENCE_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
TENOR_EVIDENCE_MIN_DAYS = 3650

_HOUR_SELECT = (
    "SELECT cpp_hours.*, cpp_contracts.code AS contract_code,"
    " cpp_contracts.capacity_w AS capacity_w FROM cpp_hours"
    " JOIN cpp_contracts ON cpp_contracts.id = cpp_hours.contract_id"
)
_HOUR_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    "hour_start",
    "load_wh",
    entity.kwh_field("load_kwh", "load_wh"),
    "generation_wh",
    entity.kwh_field("generation_kwh", "generation_wh"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
hour_row = entity.row_lookup(_HOUR_SELECT, "cpp_hours", "hourly matching record")


def matched_wh(row: Row) -> int:
    """Hourly matched energy: the lesser of load and generation."""
    return min(int(row["load_wh"]), int(row["generation_wh"]))


def present_hour(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _HOUR_SPEC)
    matched = matched_wh(row)
    presented["matched_wh"] = matched
    presented["shortfall_wh"] = int(row["load_wh"]) - matched
    presented["surplus_wh"] = int(row["generation_wh"]) - matched
    presented["cfe_bp"] = ratio_bp(matched, int(row["load_wh"]))
    return presented


get_hour = entity.derived_presenter(hour_row, present_hour)
list_hours = entity.presenting_lister(
    "list_hours",
    _HOUR_SELECT,
    _HOUR_SPEC,
    "cpp_hours.hour_start, cpp_hours.code",
    (
        ("contract_code", "cpp_contracts.code", validate.optional_code),
        ("status", "cpp_hours.status", validate.choice_filter(HOUR_STATUSES, "status")),
    ),
    get_hour,
)


def add_hour(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    hour_start: str,
    load_wh: int,
    generation_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    moment = parse_instant(hour_start, "hour_start")
    if moment.minute or moment.second or moment.microsecond:
        raise errors.ValidationError(
            "hour_start must fall on a clock hour", code="hour_not_aligned"
        )
    stamp = format_instant(moment)
    require_positive(load_wh, "load")
    require_non_negative(generation_wh, "generation")
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = cppa.require_active_contract(store, contract_code)
        if not str(contract["starts_on"]) <= stamp[:10] < str(contract["ends_on"]):
            raise errors.ValidationError(
                f"hour {stamp} lies outside contract {contract_code} term"
                f" {contract['starts_on']}..{contract['ends_on']}",
                code="hour_outside_term",
            )
        if generation_wh > int(contract["capacity_w"]):
            raise errors.ValidationError(
                f"generation {generation_wh} Wh exceeds contracted capacity"
                f" {contract['capacity_w']} W for one hour",
                code="generation_exceeds_capacity",
            )
        existing = store.fetch_one(
            "SELECT code FROM cpp_hours WHERE contract_id = ? AND hour_start = ?",
            (contract["id"], stamp),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"contract {contract_code} already has hour record"
                f" {existing['code']} for {stamp}",
                code="hour_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="cpp_hours",
            label="hourly matching record",
            values={
                "code": code,
                "contract_id": contract["id"],
                "hour_start": stamp,
                "load_wh": load_wh,
                "generation_wh": generation_wh,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="cppahour.add",
            entity="cpp_hour",
            detail=f"{stamp} on {contract_code}",
            present_row=lambda s, c: get_hour(s, c),
        )


def set_hour_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, HOUR_STATUSES, "status")
    day = day_or_today(on, "verified_on")
    with store.transaction():
        row = hour_row(store, code)
        entity.check_transition(
            "hourly matching record", code, str(row["status"]), target, HOUR_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "hourly matching record", code, "recorded", "verify it"
            )
            if day < str(row["hour_start"])[:10]:
                raise errors.ValidationError(
                    f"verified_on {day} precedes hour {row['hour_start']}",
                    code="verified_before_hour",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="cpp_hours",
            label="hourly matching record",
            row=row,
            target=target,
            transitions=HOUR_TRANSITIONS,
            audit_action="cppahour.status",
            entity="cpp_hour",
            extra=extra,
        )
        return get_hour(store, code)


_EVIDENCE_SELECT = (
    "SELECT cpp_evidence.*, cpp_contracts.code AS contract_code,"
    " cpp_contracts.signed_on AS signed_on FROM cpp_evidence"
    " JOIN cpp_contracts ON cpp_contracts.id = cpp_evidence.contract_id"
)
_EVIDENCE_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    "kind",
    "project_cod_on",
    "reference",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
evidence_row = entity.row_lookup(_EVIDENCE_SELECT, "cpp_evidence", "additionality evidence")
get_evidence = entity.presenter(evidence_row, _EVIDENCE_SPEC)
list_evidence = entity.lister(
    "list_evidence",
    _EVIDENCE_SELECT,
    _EVIDENCE_SPEC,
    "cpp_evidence.code",
    (
        ("contract_code", "cpp_contracts.code", validate.optional_code),
        ("status", "cpp_evidence.status", validate.choice_filter(EVIDENCE_STATUSES, "status")),
        ("kind", "cpp_evidence.kind", validate.choice_filter(EVIDENCE_KINDS, "kind")),
    ),
)


def add_evidence(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    kind: str,
    project_cod_on: str,
    reference: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, EVIDENCE_KINDS, "kind")
    cod = parse_day(project_cod_on, "project_cod_on")
    reference = validate.require_name(reference, "reference")
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = cppa.require_live_contract(store, contract_code)
        if kind in ("new_build", "repowering", "financial_close") and cod < parse_day(
            str(contract["signed_on"])
        ):
            raise errors.ValidationError(
                f"{kind} evidence dated {cod} precedes signing"
                f" {contract['signed_on']}; the contract cannot have caused it",
                code="evidence_before_signing",
            )
        if kind == "tenor" and cppa.term_days(contract) < TENOR_EVIDENCE_MIN_DAYS:
            raise errors.ValidationError(
                f"tenor evidence needs a term of at least"
                f" {TENOR_EVIDENCE_MIN_DAYS} days; {contract_code} runs"
                f" {cppa.term_days(contract)}",
                code="tenor_too_short",
            )
        return entity.create_row(
            store,
            actor,
            table="cpp_evidence",
            label="additionality evidence",
            values={
                "code": code,
                "contract_id": contract["id"],
                "kind": kind,
                "project_cod_on": cod.isoformat(),
                "reference": reference,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="cppaevidence.add",
            entity="cpp_evidence",
            detail=f"{kind} for {contract_code}",
            lookup=evidence_row,
            spec=_EVIDENCE_SPEC,
        )


_EVIDENCE_DECISION = entity.DatedDecision(
    anchor_column="project_cod_on",
    audit_action="cppaevidence.status",
    before_code="verified_before_cod",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="cpp_evidence",
    label="additionality evidence",
    message="additionality evidence {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="cpp_evidence",
    transitions=EVIDENCE_TRANSITIONS,
)


def set_evidence_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, EVIDENCE_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=evidence_row,
        get_one=get_evidence,
        code=code,
        target=target,
        on=on,
        decision=_EVIDENCE_DECISION,
    )
