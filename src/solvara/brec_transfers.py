"""Custody transfers: the chain of hands a battery passes through.

Each transfer names the party handing the battery over, the party
receiving it, the shipped mass and the document reference that
travels with it. The chain is continuous by construction: a new
transfer's ``from_party`` must be the party that received the
previous live transfer, only one transfer per passport may be
dispatched at a time, shipped mass may not exceed the passport
mass, and nothing ships before the passport's retirement date.
Receipt is a second-person decision dated no earlier than dispatch,
so the operator who dispatched a battery cannot also certify its
arrival. Rejected and void transfers leave the chain where it was.
"""

from __future__ import annotations

from solvara import brec_passports as passports
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_positive

TRANSFER_STATUSES = ("dispatched", "received", "rejected", "void")
TRANSFER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "dispatched": ("received", "rejected", "void"),
    "received": (),
    "rejected": (),
    "void": (),
}

_SELECT = (
    "SELECT brec_transfers.*, brec_passports.code AS passport_code,"
    " brec_passports.serial AS serial,"
    " brec_passports.mass_grams AS passport_mass_grams,"
    " brec_passports.status AS passport_status"
    " FROM brec_transfers"
    " JOIN brec_passports ON brec_passports.id = brec_transfers.passport_id"
)
_SPEC: entity.Spec = (
    "code",
    ("passport", "passport_code"),
    "serial",
    "passport_status",
    "from_party",
    "to_party",
    "shipped_on",
    "received_on",
    "mass_grams",
    entity.kg_field("mass_kg", "mass_grams"),
    "document_ref",
    "status",
    "created_by",
    "received_by",
    *entity.SPEC_TAIL,
)
transfer_row = entity.row_lookup(
    _SELECT, "brec_transfers", "custody transfer", "brec_transfer_not_found"
)


def present_transfer(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["mass_share_bp"] = ratio_bp(
        int(row["mass_grams"]), int(row["passport_mass_grams"])
    )
    presented["in_transit"] = row["status"] == "dispatched"
    return presented


get_transfer = entity.derived_presenter(transfer_row, present_transfer)
list_transfers = entity.presenting_lister(
    "list_transfers",
    _SELECT,
    _SPEC,
    "brec_transfers.shipped_on, brec_transfers.code",
    (
        ("passport_code", "brec_passports.code", validate.optional_code),
        ("status", "brec_transfers.status", validate.choice_filter(TRANSFER_STATUSES, "status")),
    ),
    get_transfer,
)


def add_transfer(
    store: Store,
    actor: str,
    *,
    code: str,
    passport_code: str,
    from_party: str,
    to_party: str,
    shipped_on: str,
    mass_grams: int,
    document_ref: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    from_party = validate.require_name(from_party, "from_party")
    to_party = validate.require_name(to_party, "to_party")
    if from_party == to_party:
        raise errors.ValidationError(
            "from_party and to_party must differ", code="brec_transfer_same_party"
        )
    shipped = parse_day(shipped_on, "shipped_on").isoformat()
    require_positive(mass_grams, "mass")
    document_ref = validate.require_name(document_ref, "document_ref")
    note = validate.optional_text(note, "note")
    with store.transaction():
        passport = passports.require_passport(store, passport_code)
        if passport["status"] in ("registered", "recycled"):
            raise errors.ConflictError(
                f"battery passport {passport_code} is {passport['status']};"
                " custody moves start at retirement",
                code="brec_passport_not_movable",
            )
        if passport["retired_on"] is not None and shipped < str(passport["retired_on"]):
            raise errors.ValidationError(
                "shipped_on precedes the passport retired_on date",
                code="brec_shipped_before_retirement",
            )
        if mass_grams > int(passport["mass_grams"]):
            raise errors.ValidationError(
                "shipped mass exceeds the passport mass",
                code="brec_transfer_mass_above_passport",
            )
        open_row = store.fetch_one(
            "SELECT code FROM brec_transfers"
            " WHERE passport_id = ? AND status = 'dispatched'",
            (passport["id"],),
        )
        if open_row is not None:
            raise errors.ConflictError(
                f"transfer {open_row['code']} is still dispatched for"
                f" {passport_code}",
                code="brec_transfer_already_open",
            )
        last = store.fetch_one(
            "SELECT to_party, received_on FROM brec_transfers"
            " WHERE passport_id = ? AND status = 'received'"
            " ORDER BY received_on DESC, id DESC LIMIT 1",
            (passport["id"],),
        )
        if last is not None:
            if from_party != str(last["to_party"]):
                raise errors.ConflictError(
                    f"custody chain break: {passport_code} was last"
                    f" received by {last['to_party']}, not {from_party}",
                    code="brec_chain_break",
                )
            if shipped < str(last["received_on"]):
                raise errors.ValidationError(
                    "shipped_on precedes the previous receipt",
                    code="brec_shipped_before_receipt",
                )
        return entity.create_row(
            store,
            actor,
            table="brec_transfers",
            label="custody transfer",
            values={
                "code": code,
                "passport_id": passport["id"],
                "from_party": from_party,
                "to_party": to_party,
                "shipped_on": shipped,
                "mass_grams": mass_grams,
                "document_ref": document_ref,
                "status": "dispatched",
                "created_by": actor,
                "note": note,
            },
            audit_action="brectransfer.add",
            entity="brec_transfer",
            detail=f"{passport_code} {from_party} -> {to_party} {mass_grams}g",
            present_row=lambda s, c: get_transfer(s, c),
        )


_TRANSFER_DECISION = entity.DatedDecision(
    anchor_column="shipped_on",
    audit_action="brectransfer.status",
    before_code="brec_received_before_shipment",
    by_column="received_by",
    date_label="received_on",
    decisive="received",
    entity="brec_transfer",
    label="custody transfer",
    message="custody transfer {code} was dispatched by {actor};"
    " a second person must receive it",
    on_column="received_on",
    table="brec_transfers",
    transitions=TRANSFER_TRANSITIONS,
)


def set_transfer_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, TRANSFER_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=transfer_row,
        get_one=get_transfer,
        code=code,
        target=target,
        on=on,
        decision=_TRANSFER_DECISION,
    )
