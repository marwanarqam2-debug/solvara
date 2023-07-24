"""Recycled-content certificates issued against processed batches.

A certificate is a snapshot, not a live view: input, accounted and
recovered mass, the recovery rate and the recycled-content share are
frozen at issuance from verified recovery only, together with
whether the contract target was met. Later records cannot quietly
rewrite a certificate a customer already holds. Issuance needs a
processed or closed batch with a complete-enough mass balance and
no unverified recovery; verification and revocation are
second-person acts, and revocation needs a stated reason. One live
certificate per batch: a replacement is issued only after the old
one is revoked, so two certificates never claim the same mass.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.recycling import CLOSE_TOLERANCE_BP, batch_input_grams, mass_balance
from solvara.recycling_batches import batch_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_kg, ratio_bp

CERT_STATUSES = ("issued", "verified", "revoked")
CERT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "issued": ("verified", "revoked"),
    "verified": ("revoked",),
    "revoked": (),
}

_CERT_SELECT = (
    "SELECT recycled_certificates.*, eol_batches.code AS batch_code,"
    " sites.code AS site_code,"
    " recycling_contracts.code AS contract_code,"
    " recycling_contracts.recycler AS recycler,"
    " recycling_contracts.target_recovery_bp AS contract_target_bp"
    " FROM recycled_certificates"
    " JOIN eol_batches ON eol_batches.id = recycled_certificates.batch_id"
    " JOIN sites ON sites.id = eol_batches.site_id"
    " JOIN recycling_contracts"
    "   ON recycling_contracts.id = recycled_certificates.contract_id"
)
_CERT_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("site", "site_code"),
    ("contract", "contract_code"),
    "recycler",
    "issuer",
    "issued_on",
    "input_mass_grams",
    entity.kg_field("input_mass_kg", "input_mass_grams"),
    "accounted_mass_grams",
    "recovered_mass_grams",
    entity.kg_field("recovered_mass_kg", "recovered_mass_grams"),
    "recovery_rate_bp",
    entity.bp_field("recovery_rate_percent", "recovery_rate_bp"),
    "recycled_content_bp",
    entity.bp_field("recycled_content_percent", "recycled_content_bp"),
    entity.bool_field("meets_target"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    "revoked_by",
    "revoked_on",
    "revoke_reason",
    *entity.SPEC_TAIL,
)
cert_row = entity.row_lookup(_CERT_SELECT, "recycled_certificates", "recycled certificate")


def present_cert(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CERT_SPEC)
    presented["accounted_bp"] = ratio_bp(
        int(row["accounted_mass_grams"]), int(row["input_mass_grams"])
    )
    presented["unaccounted_grams"] = int(row["input_mass_grams"]) - int(row["accounted_mass_grams"])
    presented["contract_target_bp"] = int(row["contract_target_bp"])
    presented["margin_bp"] = int(row["recovery_rate_bp"]) - int(row["contract_target_bp"])
    return presented


get_cert = entity.derived_presenter(cert_row, present_cert)

list_certs = entity.presenting_lister(
    "list_certs",
    _CERT_SELECT,
    _CERT_SPEC,
    "recycled_certificates.issued_on, recycled_certificates.code",
    (
        ("batch_code", "eol_batches.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("contract_code", "recycling_contracts.code", validate.optional_code),
        (
            "status",
            "recycled_certificates.status",
            validate.choice_filter(CERT_STATUSES, "status"),
        ),
    ),
    get_cert,
)


def add_cert(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    issuer: str,
    issued_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    issuer = validate.require_name(issuer, "issuer", max_len=120)
    issued = parse_day(issued_on, "issued_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = batch_row(store, batch_code)
        if batch["status"] not in ("processed", "closed"):
            raise errors.ConflictError(
                f"eol batch {batch_code} is {batch['status']}; certificates"
                " are issued for processed or closed batches",
                code="batch_not_processed",
            )
        if batch["contract_id"] is None:  # pragma: no cover - processing gate
            raise errors.ConflictError(
                f"eol batch {batch_code} has no recycler contract assigned",
                code="contract_required",
            )
        if issued.isoformat() < str(batch["retired_on"]):
            raise errors.ValidationError(
                f"issued_on {issued} precedes retirement {batch['retired_on']}",
                code="issued_before_retirement",
            )
        live = store.fetch_one(
            "SELECT code FROM recycled_certificates WHERE batch_id = ?"
            " AND status != 'revoked' ORDER BY code LIMIT 1",
            (batch["id"],),
        )
        if live is not None:
            raise errors.ConflictError(
                f"eol batch {batch_code} already holds live certificate"
                f" {live['code']}; revoke it before reissuing",
                code="certificate_already_issued",
            )
        balance = mass_balance(store, batch["id"])
        if balance["recorded_grams"]:
            raise errors.ConflictError(
                f"eol batch {batch_code} still has unverified recovery;"
                " verify or reject it before certifying",
                code="recovery_unverified",
            )
        input_grams = batch_input_grams(batch)
        accounted = balance["verified_grams"]
        accounted_bp = ratio_bp(accounted, input_grams) or 0
        if accounted_bp < 10_000 - CLOSE_TOLERANCE_BP:
            raise errors.ConflictError(
                f"eol batch {batch_code} mass balance accounts for"
                f" {format_kg(accounted)} of {format_kg(input_grams)} kg"
                f" ({accounted_bp} bp); certification needs at least"
                f" {10_000 - CLOSE_TOLERANCE_BP} bp accounted",
                code="mass_balance_incomplete",
            )
        recovered = balance["recovered_grams"]
        rate_bp = ratio_bp(recovered, input_grams) or 0
        target_bp = int(batch["contract_target_bp"])
        return entity.create_row(
            store,
            actor,
            table="recycled_certificates",
            label="recycled certificate",
            values={
                "code": code,
                "batch_id": batch["id"],
                "contract_id": batch["contract_id"],
                "issuer": issuer,
                "issued_on": issued.isoformat(),
                "input_mass_grams": input_grams,
                "accounted_mass_grams": accounted,
                "recovered_mass_grams": recovered,
                "recovery_rate_bp": rate_bp,
                "recycled_content_bp": ratio_bp(recovered, accounted) or 0,
                "meets_target": int(rate_bp >= target_bp),
                "status": "issued",
                "created_by": actor,
                "note": note,
            },
            audit_action="recyclecert.add",
            entity="recycled_certificate",
            detail=(
                f"{format_kg(recovered)} kg recovered of"
                f" {format_kg(input_grams)} kg ({rate_bp} bp) for"
                f" {batch_code} by {issuer}"
            ),
            present_row=lambda s, c: get_cert(s, c),
        )


def set_cert_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    reason: str = "",
) -> Payload:
    """issued -> verified -> revoked; both moves second-person."""
    target = validate.require_choice(status, CERT_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else now_utc().date().isoformat()
    reason = validate.optional_text(reason, "reason")
    with store.transaction():
        row = cert_row(store, code)
        entity.check_transition(
            "recycled certificate", code, str(row["status"]), target, CERT_TRANSITIONS
        )
        entity.require_second_person(
            row["created_by"],
            actor,
            f"recycled certificate {code} was issued by {actor};"
            f" a second person must mark it {target}",
        )
        if day < str(row["issued_on"]):
            raise errors.ValidationError(
                f"{target} on {day} precedes issuance {row['issued_on']}",
                code="decided_before_issuance",
            )
        extra: dict[str, object] = {}
        if target == "verified":
            extra = {"verified_by": actor, "verified_on": day}
        elif target == "revoked":
            if not reason:
                raise errors.ValidationError(
                    "revoking a certificate needs a reason (--reason)",
                    code="revoke_reason_required",
                )
            extra = {"revoked_by": actor, "revoked_on": day, "revoke_reason": reason}
        entity.apply_status_change(
            store,
            actor,
            table="recycled_certificates",
            label="recycled certificate",
            row=row,
            target=target,
            transitions=CERT_TRANSITIONS,
            audit_action="recyclecert.status",
            entity="recycled_certificate",
            extra=extra,
        )
        return get_cert(store, code)
