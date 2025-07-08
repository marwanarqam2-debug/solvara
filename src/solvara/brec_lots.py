"""Processing lots: each recycling stage's input and output mass.

A lot records one stage at one facility -- discharge, dismantle,
shred, then a terminal hydromet, pyromet or direct-recycling step.
Stages run in order and mass only decays: a lot's input may not
exceed the passport mass or the previous live lot's output, its
output may not exceed its input, and a terminal stage closes the
sequence to further lots. Only collected or processing passports
take lots, and never while a custody transfer is still dispatched,
so a battery cannot be processed while it is on a truck.
Verification is second-person; only verified lots let a passport
be marked recycled. Yield and loss derive from the stored masses.
"""

from __future__ import annotations

from solvara import brec_passports as passports
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

PROCESSES = (
    "discharge",
    "dismantle",
    "shred",
    "hydromet",
    "pyromet",
    "direct_recycling",
)
PROCESS_RANK = {
    "discharge": 0,
    "dismantle": 1,
    "shred": 2,
    "hydromet": 3,
    "pyromet": 3,
    "direct_recycling": 3,
}
TERMINAL_PROCESSES = ("hydromet", "pyromet", "direct_recycling")
LOT_STATUSES = ("recorded", "verified", "void")
LOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}

_SELECT = (
    "SELECT brec_lots.*, brec_passports.code AS passport_code,"
    " brec_passports.serial AS serial,"
    " brec_passports.chemistry AS chemistry,"
    " brec_passports.mass_grams AS passport_mass_grams,"
    " brec_passports.status AS passport_status"
    " FROM brec_lots"
    " JOIN brec_passports ON brec_passports.id = brec_lots.passport_id"
)
_SPEC: entity.Spec = (
    "code",
    ("passport", "passport_code"),
    "serial",
    "chemistry",
    "passport_status",
    "facility",
    "process",
    "processed_on",
    "input_grams",
    entity.kg_field("input_kg", "input_grams"),
    "output_grams",
    entity.kg_field("output_kg", "output_grams"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
lot_row = entity.row_lookup(_SELECT, "brec_lots", "processing lot", "brec_lot_not_found")


def present_lot(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    input_grams = int(row["input_grams"])
    output_grams = int(row["output_grams"])
    presented["loss_grams"] = input_grams - output_grams
    presented["yield_bp"] = ratio_bp(output_grams, input_grams)
    presented["input_share_bp"] = ratio_bp(input_grams, int(row["passport_mass_grams"]))
    presented["terminal"] = row["process"] in TERMINAL_PROCESSES
    return presented


get_lot = entity.derived_presenter(lot_row, present_lot)
list_lots = entity.presenting_lister(
    "list_lots",
    _SELECT,
    _SPEC,
    "brec_lots.processed_on, brec_lots.code",
    (
        ("passport_code", "brec_passports.code", validate.optional_code),
        ("status", "brec_lots.status", validate.choice_filter(LOT_STATUSES, "status")),
        ("process", "brec_lots.process", validate.choice_filter(PROCESSES, "process")),
    ),
    get_lot,
)


def require_lot(store: Store, code: str) -> Row:
    """Lot row for an assay; void lots take none."""
    row = lot_row(store, code)
    if row["status"] == "void":
        raise errors.ConflictError(f"processing lot {code} is void", code="brec_lot_void")
    return row


def add_lot(
    store: Store,
    actor: str,
    *,
    code: str,
    passport_code: str,
    facility: str,
    process: str,
    processed_on: str,
    input_grams: int,
    output_grams: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    facility = validate.require_name(facility, "facility")
    process = validate.require_choice(process, PROCESSES, "process")
    processed = parse_day(processed_on, "processed_on").isoformat()
    require_positive(input_grams, "input_mass")
    require_non_negative(output_grams, "output_mass")
    if output_grams > input_grams:
        raise errors.ValidationError(
            "output mass exceeds input mass", code="brec_output_above_input"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        passport = passports.require_passport(store, passport_code)
        if passport["status"] not in ("collected", "processing"):
            raise errors.ConflictError(
                f"battery passport {passport_code} is {passport['status']};"
                " lots need a collected or processing passport",
                code="brec_passport_not_processable",
            )
        if passport["retired_on"] is not None and processed < str(passport["retired_on"]):
            raise errors.ValidationError(
                "processed_on precedes the passport retired_on date",
                code="brec_processed_before_retirement",
            )
        if input_grams > int(passport["mass_grams"]):
            raise errors.ValidationError(
                "lot input exceeds the passport mass",
                code="brec_input_above_passport",
            )
        dispatched = store.fetch_one(
            "SELECT code FROM brec_transfers"
            " WHERE passport_id = ? AND status = 'dispatched'",
            (passport["id"],),
        )
        if dispatched is not None:
            raise errors.ConflictError(
                f"transfer {dispatched['code']} is still dispatched for"
                f" {passport_code}",
                code="brec_transfer_open",
            )
        previous = store.fetch_one(
            "SELECT process, output_grams, processed_on FROM brec_lots"
            " WHERE passport_id = ? AND status <> 'void'"
            " ORDER BY id DESC LIMIT 1",
            (passport["id"],),
        )
        if previous is not None:
            if str(previous["process"]) in TERMINAL_PROCESSES:
                raise errors.ConflictError(
                    f"{passport_code} already passed terminal stage"
                    f" {previous['process']}",
                    code="brec_terminal_stage_done",
                )
            if PROCESS_RANK[process] < PROCESS_RANK[str(previous["process"])]:
                raise errors.ConflictError(
                    f"stage {process} follows {previous['process']} out of order",
                    code="brec_stage_out_of_order",
                )
            if input_grams > int(previous["output_grams"]):
                raise errors.ValidationError(
                    "lot input exceeds the previous stage output",
                    code="brec_input_above_previous_output",
                )
            if processed < str(previous["processed_on"]):
                raise errors.ValidationError(
                    "processed_on precedes the previous stage",
                    code="brec_processed_out_of_order",
                )
        return entity.create_row(
            store,
            actor,
            table="brec_lots",
            label="processing lot",
            values={
                "code": code,
                "passport_id": passport["id"],
                "facility": facility,
                "process": process,
                "processed_on": processed,
                "input_grams": input_grams,
                "output_grams": output_grams,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="breclot.add",
            entity="brec_lot",
            detail=f"{passport_code} {process} {input_grams}g->{output_grams}g",
            present_row=lambda s, c: get_lot(s, c),
        )


_LOT_DECISION = entity.DatedDecision(
    anchor_column="processed_on",
    audit_action="breclot.status",
    before_code="brec_verified_before_processing",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="brec_lot",
    label="processing lot",
    message="processing lot {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="brec_lots",
    transitions=LOT_TRANSITIONS,
)


def set_lot_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LOT_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=lot_row,
        get_one=get_lot,
        code=code,
        target=target,
        on=on,
        decision=_LOT_DECISION,
    )
