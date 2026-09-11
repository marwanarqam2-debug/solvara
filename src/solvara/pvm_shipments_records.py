"""PV module certifications and shipments to sites.

Split from ``pvm_shipments`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``pvm_shipments``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, pvm_batches, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day, today_iso

STANDARDS = (
    "iec_61215",
    "iec_61730",
    "ul_61730",
    "iec_61701",
    "iec_62716",
    "iec_62804",
    "iec_61215_2",
)
CERT_STATUSES = ("draft", "active", "suspended", "expired", "withdrawn")
CERT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "withdrawn"),
    "active": ("suspended", "expired", "withdrawn"),
    "suspended": ("active", "expired", "withdrawn"),
    "expired": ("withdrawn",),
    "withdrawn": (),
}
SHIPMENT_STATUSES = (
    "planned",
    "dispatched",
    "in_transit",
    "delivered",
    "rejected",
    "cancelled",
)
SHIPMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("dispatched", "cancelled"),
    "dispatched": ("in_transit", "delivered", "rejected"),
    "in_transit": ("delivered", "rejected"),
    "delivered": (),
    "rejected": (),
    "cancelled": (),
}
# Shipment states that promise modules against batch availability.
PROMISED_STATUSES = ("planned", "dispatched", "in_transit", "delivered")

_CERT_SELECT = (
    "SELECT pvm_certifications.*, pvm_batches.code AS batch_code,"
    " pvm_batches.model AS model FROM pvm_certifications"
    " JOIN pvm_batches ON pvm_batches.id = pvm_certifications.batch_id"
)
_CERT_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    "model",
    "standard",
    "cert_body",
    "certificate_no",
    "issued_on",
    "expires_on",
    "status",
    "approved_by",
    "approved_on",
    "created_by",
    *entity.SPEC_TAIL,
)
cert_row = entity.row_lookup(_CERT_SELECT, "pvm_certifications", "certification")

_SHIPMENT_SELECT = (
    "SELECT pvm_shipments.*, pvm_batches.code AS batch_code,"
    " pvm_batches.model AS model, sites.code AS site_code"
    " FROM pvm_shipments"
    " JOIN pvm_batches ON pvm_batches.id = pvm_shipments.batch_id"
    " JOIN sites ON sites.id = pvm_shipments.site_id"
)
_SHIPMENT_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    "model",
    ("site", "site_code"),
    "modules",
    "carrier",
    "status",
    "shipped_on",
    "delivered_on",
    "created_by",
    *entity.SPEC_TAIL,
)
shipment_row = entity.row_lookup(_SHIPMENT_SELECT, "pvm_shipments", "shipment")


def present_cert(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CERT_SPEC)
    today = today_iso()
    presented["expired_by_date"] = bool(
        row["status"] == "active" and str(row["expires_on"]) < today
    )
    presented["days_to_expiry"] = (
        parse_day(str(row["expires_on"]), "expires_on") - parse_day(today, "today")
    ).days
    return presented


get_cert = entity.derived_presenter(cert_row, present_cert)
list_certs = entity.presenting_lister(
    "list_certs",
    _CERT_SELECT,
    _CERT_SPEC,
    "pvm_certifications.expires_on, pvm_certifications.code",
    (
        ("batch_code", "pvm_batches.code", validate.optional_code),
        ("standard", "pvm_certifications.standard", validate.choice_filter(STANDARDS, "standard")),
        ("status", "pvm_certifications.status", validate.choice_filter(CERT_STATUSES, "status")),
    ),
    get_cert,
)


def add_cert(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    standard: str,
    cert_body: str,
    certificate_no: str,
    issued_on: str,
    expires_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    standard = validate.require_choice(standard, STANDARDS, "standard")
    cert_body = validate.require_name(cert_body, "cert_body")
    certificate_no = validate.require_name(certificate_no, "certificate_no", max_len=80)
    issued = parse_day(issued_on, "issued_on")
    expires = parse_day(expires_on, "expires_on")
    if expires <= issued:
        raise errors.ValidationError(
            f"expires_on {expires} must follow issued_on {issued}",
            code="cert_expiry_not_after_issue",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = pvm_batches.batch_row(store, batch_code)
        if batch["status"] in ("cancelled", "closed"):
            raise errors.ConflictError(
                f"module batch {batch_code} is {batch['status']}",
                code="batch_closed",
            )
        clash = store.fetch_one(
            "SELECT code FROM pvm_certifications WHERE certificate_no = ?",
            (certificate_no,),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"certificate {certificate_no} already belongs to"
                f" certification {clash['code']}",
                code="certificate_duplicate",
            )
        live = store.fetch_one(
            "SELECT code FROM pvm_certifications WHERE batch_id = ?"
            " AND standard = ? AND status IN ('draft','active','suspended')"
            " ORDER BY code LIMIT 1",
            (batch["id"], standard),
        )
        if live is not None:
            raise errors.ConflictError(
                f"batch {batch_code} already has live {standard}" f" certification {live['code']}",
                code="certification_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="pvm_certifications",
            label="certification",
            values={
                "code": code,
                "batch_id": batch["id"],
                "standard": standard,
                "cert_body": cert_body,
                "certificate_no": certificate_no,
                "issued_on": issued.isoformat(),
                "expires_on": expires.isoformat(),
                "status": "draft",
                "approved_by": None,
                "approved_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvcert.add",
            entity="pvm_certification",
            detail=f"{standard} {certificate_no} for {batch_code}",
            present_row=lambda s, c: get_cert(s, c),
        )
