"""PV module certifications and shipments to sites.

A certification ties one batch to one standard (IEC 61215 design
qualification, IEC/UL 61730 safety, salt-mist, ammonia and PID
sequences) with the issuing body and certificate number. It
registers draft, is approved second-person into active, and may be
suspended, expire or be withdrawn; an active certification past
its expiry date is presented expired-by-date so reporting never
relies on someone remembering to move it.

A shipment moves finished modules from a batch to a destination
site. Planning needs a completed or shipped batch with an active
certification — uncertified modules do not leave the factory —
and the planned quantity may not exceed the verified-passed
modules not already promised to a live shipment. Dispatch stamps
the shipped date and marks the batch shipped in the same
transaction; delivery and rejection stamp the arrival date, and a
rejected shipment's modules return to the available pool because
availability only counts dispatched, in-transit and delivered
shipments.
"""

from __future__ import annotations

from solvara import entity, errors, pvm_batches, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, today_iso
from solvara.units import require_positive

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


def set_cert_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (second person) / suspended / expired / withdrawn."""
    target = validate.require_choice(status, CERT_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = cert_row(store, code)
        entity.check_transition("certification", code, str(row["status"]), target, CERT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active" and row["status"] == "draft":
            entity.second_person(
                row, "created_by", actor, "certification", code, "recorded", "approve it"
            )
            if day < str(row["issued_on"]):
                raise errors.ValidationError(
                    f"approved_on {day} precedes issued_on {row['issued_on']}",
                    code="approved_before_issued",
                )
            if day > str(row["expires_on"]):
                raise errors.ConflictError(
                    f"certification {code} expired on {row['expires_on']}",
                    code="certification_expired",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "expired" and day <= str(row["expires_on"]):
            raise errors.ConflictError(
                f"certification {code} does not expire until" f" {row['expires_on']}",
                code="certification_not_expired",
            )
        entity.apply_status_change(
            store,
            actor,
            table="pvm_certifications",
            label="certification",
            row=row,
            target=target,
            transitions=CERT_TRANSITIONS,
            audit_action="pvcert.status",
            entity="pvm_certification",
            extra=extra,
        )
        return get_cert(store, code)


def active_certification(store: Store, batch_id: int, on: str) -> Row | None:
    """An active, unexpired certification for the batch, if any."""
    return store.fetch_one(
        "SELECT * FROM pvm_certifications WHERE batch_id = ?"
        " AND status = 'active' AND issued_on <= ? AND expires_on >= ?"
        " ORDER BY expires_on, code LIMIT 1",
        (batch_id, on, on),
    )


def promised_modules(store: Store, batch_id: int) -> int:
    """Modules promised to live shipments of the batch."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(modules), 0) AS modules FROM pvm_shipments"
            " WHERE batch_id = ? AND status IN"
            " ('planned','dispatched','in_transit','delivered')",
            (batch_id,),
        )
    )
    return int(row["modules"])


def present_shipment(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SHIPMENT_SPEC)
    batch = pvm_batches.batch_row(store, str(row["batch_code"]))
    totals = pvm_batches.batch_totals(store, int(batch["id"]))
    presented["batch_status"] = batch["status"]
    presented["batch_available_modules"] = int(totals["passed_modules"]) - promised_modules(
        store, int(batch["id"])
    )
    presented["nameplate_w"] = int(row["modules"]) * int(batch["module_power_w"])
    return presented


get_shipment = entity.derived_presenter(shipment_row, present_shipment)
list_shipments = entity.presenting_lister(
    "list_shipments",
    _SHIPMENT_SELECT,
    _SHIPMENT_SPEC,
    "pvm_shipments.code",
    (
        ("batch_code", "pvm_batches.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "pvm_shipments.status",
            validate.choice_filter(SHIPMENT_STATUSES, "status"),
        ),
    ),
    get_shipment,
)


def add_shipment(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    site_code: str,
    modules: int,
    carrier: str,
    on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(modules, "modules")
    carrier = validate.require_name(carrier, "carrier")
    day = day_or_today(on)
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = pvm_batches.batch_row(store, batch_code)
        if batch["status"] not in ("completed", "shipped"):
            raise errors.ConflictError(
                f"module batch {batch_code} is {batch['status']};"
                " shipments need a completed batch",
                code="batch_not_completed",
            )
        if active_certification(store, int(batch["id"]), day) is None:
            raise errors.ConflictError(
                f"batch {batch_code} has no active certification on {day}",
                code="batch_not_certified",
            )
        site = sites.require_open_site(store, site_code)
        totals = pvm_batches.batch_totals(store, int(batch["id"]))
        available = int(totals["passed_modules"]) - promised_modules(store, int(batch["id"]))
        if modules > available:
            raise errors.ConflictError(
                f"shipment of {modules} modules exceeds the {available}"
                f" verified-passed modules still available",
                code="shipment_over_available",
            )
        return entity.create_row(
            store,
            actor,
            table="pvm_shipments",
            label="shipment",
            values={
                "code": code,
                "batch_id": batch["id"],
                "site_id": site["id"],
                "modules": modules,
                "carrier": carrier,
                "status": "planned",
                "shipped_on": None,
                "delivered_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvshipment.add",
            entity="pvm_shipment",
            detail=f"{modules} modules of {batch_code} to {site_code}",
            present_row=lambda s, c: get_shipment(s, c),
        )


def set_shipment_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """planned -> dispatched -> in_transit -> delivered / rejected.

    Dispatch stamps shipped_on and marks a completed batch shipped
    in the same transaction; delivery and rejection stamp
    delivered_on, never before the shipped date.
    """
    target = validate.require_choice(status, SHIPMENT_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = shipment_row(store, code)
        entity.check_transition("shipment", code, str(row["status"]), target, SHIPMENT_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "dispatched":
            batch = pvm_batches.batch_row(store, str(row["batch_code"]))
            if batch["completed_on"] is not None and day < str(batch["completed_on"]):
                raise errors.ValidationError(
                    f"shipped_on {day} precedes batch completion" f" {batch['completed_on']}",
                    code="shipped_before_completed",
                )
            if active_certification(store, int(batch["id"]), day) is None:
                raise errors.ConflictError(
                    f"batch {row['batch_code']} has no active" f" certification on {day}",
                    code="batch_not_certified",
                )
            extra = {"shipped_on": day}
        if target in ("delivered", "rejected"):
            if day < str(row["shipped_on"]):
                raise errors.ValidationError(
                    f"delivered_on {day} precedes shipped_on" f" {row['shipped_on']}",
                    code="delivered_before_shipped",
                )
            extra = {"delivered_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="pvm_shipments",
            label="shipment",
            row=row,
            target=target,
            transitions=SHIPMENT_TRANSITIONS,
            audit_action="pvshipment.status",
            entity="pvm_shipment",
            extra=extra,
        )
        if target == "dispatched":
            batch = pvm_batches.batch_row(store, str(row["batch_code"]))
            if batch["status"] == "completed":
                entity.apply_status_change(
                    store,
                    actor,
                    table="pvm_batches",
                    label="module batch",
                    row=batch,
                    target="shipped",
                    transitions=pvm_batches.BATCH_TRANSITIONS,
                    audit_action="pvbatch.status",
                    entity="pvm_batch",
                )
        return get_shipment(store, code)
