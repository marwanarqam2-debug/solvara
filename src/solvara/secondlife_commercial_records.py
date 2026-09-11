"""Second-life deployments, resale/lease contracts, warranties.

Split from ``secondlife_commercial`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``secondlife_commercial``, which
import surface.
"""

from __future__ import annotations  # noqa: I001


from solvara import entity, errors, sites, validate
from solvara.entity_lifecycle import (
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
)
from solvara.render import Payload
from solvara.secondlife_ops import batch_row, batch_totals
from solvara.secondlife_outcomes import (
    DISPOSITION_METHODS as DISPOSITION_METHODS,
    DISPOSITION_STATUSES as DISPOSITION_STATUSES,
    DISPOSITION_TRANSITIONS as DISPOSITION_TRANSITIONS,
    INCIDENT_KINDS as INCIDENT_KINDS,
    INCIDENT_SEVERITIES as INCIDENT_SEVERITIES,
    INCIDENT_STATUSES as INCIDENT_STATUSES,
    INCIDENT_TRANSITIONS as INCIDENT_TRANSITIONS,
    add_disposition as add_disposition,
    add_incident as add_incident,
    disposition_row as disposition_row,
    get_disposition as get_disposition,
    get_incident as get_incident,
    incident_row as incident_row,
    list_dispositions as list_dispositions,
    list_incidents as list_incidents,
    present_disposition as present_disposition,
    set_disposition_status as set_disposition_status,
    set_incident_status as set_incident_status,
)
from solvara.secondlife_warranty import (
    CLAIM_KINDS as CLAIM_KINDS,
    CLAIM_STATUSES as CLAIM_STATUSES,
    CLAIM_TRANSITIONS as CLAIM_TRANSITIONS,
    WARRANTY_STATUSES as WARRANTY_STATUSES,
    WARRANTY_TRANSITIONS as WARRANTY_TRANSITIONS,
    add_claim as add_claim,
    add_warranty as add_warranty,
    claim_row as claim_row,
    get_claim as get_claim,
    get_warranty as get_warranty,
    list_claims as list_claims,
    list_warranties as list_warranties,
    present_warranty as present_warranty,
    set_claim_status as set_claim_status,
    set_warranty_status as set_warranty_status,
    warranty_row as warranty_row,
)
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_kwh, require_positive

DEPLOYMENT_STATUSES = ("planned", "active", "suspended", "decommissioned", "returned")
DEPLOYMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "decommissioned"),
    "active": ("suspended", "decommissioned", "returned"),
    "suspended": ("active", "decommissioned", "returned"),
    "decommissioned": (),
    "returned": (),
}
CONTRACT_KINDS = ("sale", "lease")
CONTRACT_STATUSES = DRAFT_STATUSES
CONTRACT_TRANSITIONS = DRAFT_LIFECYCLE
_DEPLOYMENT_SELECT = (
    "SELECT sl_deployments.*, sl_batches.code AS batch_code,"
    " sl_batches.application AS application,"
    " sl_batches.status AS batch_status, sites.code AS site_code"
    " FROM sl_deployments"
    " JOIN sl_batches ON sl_batches.id = sl_deployments.batch_id"
    " JOIN sites ON sites.id = sl_deployments.site_id"
)
_DEPLOYMENT_SPEC: entity.Spec = (
    "code",
    ("batch", "batch_code"),
    ("site", "site_code"),
    "customer",
    "application",
    "installed_on",
    "contracted_capacity_wh",
    entity.kwh_field("contracted_capacity_kwh", "contracted_capacity_wh"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
deployment_row = entity.row_lookup(_DEPLOYMENT_SELECT, "sl_deployments", "second-life deployment")


def present_deployment(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DEPLOYMENT_SPEC)
    totals = batch_totals(store, row["batch_id"])
    presented["usable_capacity_wh"] = int(totals["usable_wh"])
    presented["usable_capacity_kwh"] = format_kwh(int(totals["usable_wh"]))
    presented["module_count"] = int(totals["modules"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM sl_contracts WHERE deployment_id = ?"
            "   AND status = 'active') AS contracts,"
            " (SELECT COUNT(*) FROM sl_warranties WHERE deployment_id = ?"
            "   AND status = 'active') AS warranties,"
            " (SELECT COUNT(*) FROM sl_incidents WHERE deployment_id = ?"
            "   AND status != 'closed') AS incidents",
            (row["id"],) * 3,
        )
    )
    presented["active_contract_count"] = int(counts["contracts"])
    presented["active_warranty_count"] = int(counts["warranties"])
    presented["open_incident_count"] = int(counts["incidents"])
    return presented


get_deployment = entity.derived_presenter(deployment_row, present_deployment)
list_deployments = entity.presenting_lister(
    "list_deployments",
    _DEPLOYMENT_SELECT,
    _DEPLOYMENT_SPEC,
    "sl_deployments.code",
    (
        ("batch_code", "sl_batches.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "sl_deployments.status", validate.choice_filter(DEPLOYMENT_STATUSES, "status")),
    ),
    get_deployment,
)


def add_deployment(
    store: Store,
    actor: str,
    *,
    code: str,
    batch_code: str,
    site_code: str,
    customer: str,
    contracted_capacity_wh: int,
    installed_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    customer = validate.require_name(customer, "customer")
    require_positive(contracted_capacity_wh, "contracted_capacity")
    installed = parse_day(installed_on, "installed_on").isoformat() if installed_on else None
    note = validate.optional_text(note, "note")
    with store.transaction():
        batch = batch_row(store, batch_code)
        if batch["status"] != "certified":
            raise errors.ConflictError(
                f"second-life batch {batch_code} is {batch['status']};"
                " only certified batches deploy",
                code="batch_not_certified",
            )
        usable = int(batch_totals(store, batch["id"])["usable_wh"])
        if contracted_capacity_wh > usable:
            raise errors.ValidationError(
                f"contracted {contracted_capacity_wh} Wh exceeds batch usable {usable} Wh",
                code="contracted_exceeds_usable",
            )
        live = store.fetch_one(
            "SELECT code FROM sl_deployments WHERE batch_id = ?"
            " AND status IN ('planned','active','suspended') LIMIT 1",
            (batch["id"],),
        )
        if live is not None:
            raise errors.ConflictError(
                f"second-life batch {batch_code} already has live deployment {live['code']}",
                code="batch_already_deployed",
            )
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="sl_deployments",
            label="second-life deployment",
            values={
                "code": code,
                "batch_id": batch["id"],
                "site_id": site["id"],
                "customer": customer,
                "installed_on": installed,
                "contracted_capacity_wh": contracted_capacity_wh,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="sldeployment.add",
            entity="sl_deployment",
            detail=f"batch {batch_code} for {customer} at {site_code}",
            present_row=lambda s, c: get_deployment(s, c),
        )
