"""Financial assurance for decommissioning obligations.

Restoration is promised years before it is paid for, so the money
must be secured while the plant still earns: surety bonds, letters
of credit, escrow, parent guarantees or insurance registered
against the program, active only with a named issuer and an expiry
past issue. Program activation counts only active assurance
running through the planned end. Release waits until the program
is completed or cancelled; calling a bond is the regulator's
remedy and is terminal, and a bond cannot expire on paper before
its expiry date.
"""

from __future__ import annotations

from solvara import decom_programs as programs
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import require_positive

BOND_KINDS = (
    "surety_bond",
    "letter_of_credit",
    "escrow",
    "parent_guarantee",
    "insurance",
)
BOND_STATUSES = ("draft", "active", "released", "expired", "called", "cancelled")
BOND_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("released", "expired", "called"),
    "released": (),
    "expired": (),
    "called": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT decom_bonds.*, decom_programs.code AS program_code,"
    " decom_programs.status AS program_status FROM decom_bonds"
    " JOIN decom_programs ON decom_programs.id = decom_bonds.program_id"
)
_SPEC: entity.Spec = (
    "code",
    ("program", "program_code"),
    "program_status",
    "kind",
    "issuer",
    "amount_cents",
    entity.cents_field("amount_usd", "amount_cents"),
    "issued_on",
    "expires_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
bond_row = entity.row_lookup(_SELECT, "decom_bonds", "assurance bond", "decom_bond_not_found")
get_bond = entity.presenter(bond_row, _SPEC)
list_bonds = entity.lister(
    "list_bonds",
    _SELECT,
    _SPEC,
    "decom_bonds.expires_on, decom_bonds.code",
    (
        ("program_code", "decom_programs.code", validate.optional_code),
        ("status", "decom_bonds.status", validate.choice_filter(BOND_STATUSES, "status")),
        ("kind", "decom_bonds.kind", validate.choice_filter(BOND_KINDS, "kind")),
    ),
)


def add_bond(
    store: Store,
    actor: str,
    *,
    code: str,
    program_code: str,
    kind: str,
    issuer: str,
    amount_cents: int,
    issued_on: str,
    expires_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, BOND_KINDS, "kind")
    issuer = validate.require_name(issuer, "issuer")
    require_positive(amount_cents, "amount")
    issued = parse_day(issued_on, "issued_on").isoformat()
    expires = parse_day(expires_on, "expires_on").isoformat()
    if expires <= issued:
        raise errors.ValidationError(
            "expires_on must fall after issued_on", code="decom_bond_window_invalid"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        program = programs.require_program(store, program_code)
        return entity.create_row(
            store,
            actor,
            table="decom_bonds",
            label="assurance bond",
            values={
                "code": code,
                "program_id": program["id"],
                "kind": kind,
                "issuer": issuer,
                "amount_cents": amount_cents,
                "issued_on": issued,
                "expires_on": expires,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="decombond.add",
            entity="decom_bond",
            detail=f"{program_code} {kind} {amount_cents}c until {expires}",
            lookup=bond_row,
            spec=_SPEC,
        )


def set_bond_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, BOND_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "released":
            program_status = str(row["program_status"])
            if program_status not in ("completed", "cancelled"):
                raise errors.ConflictError(
                    f"assurance bond {code} cannot be released while"
                    f" its program is {program_status}",
                    code="decom_bond_release_early",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="decom_bonds",
        label="assurance bond",
        lookup=bond_row,
        code=code,
        target=target,
        transitions=BOND_TRANSITIONS,
        audit_action="decombond.status",
        entity="decom_bond",
        spec=_SPEC,
        guard=guard,
        expires_on="expires_on",
    )
