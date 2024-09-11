"""Second-life deployments, resale/lease contracts, warranties.

A certified batch deploys once at a time: contracted capacity may
not exceed the batch's verified usable watt-hours, activation
installs its modules and is refused while a critical safety
incident is open on the deployment. Sale and lease contracts and
warranties run over exact date windows that may not overlap another
live contract or warranty on the same deployment; lease value is
the monthly price times whole calendar months, never prorated by
guesswork. Warranty claims are bounded by the claim limit and by
what earlier paid claims already consumed, capacity-shortfall
claims must actually measure below the warranted floor, and
approval is second-person.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.secondlife_ops import batch_row, batch_totals
from solvara.secondlife_packs import open_critical_incident
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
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
CONTRACT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
CONTRACT_TRANSITIONS = entity.DRAFT_LIFECYCLE
WARRANTY_STATUSES = CONTRACT_STATUSES
WARRANTY_TRANSITIONS = entity.DRAFT_LIFECYCLE
CLAIM_KINDS = ("capacity_shortfall", "defect", "safety")
CLAIM_STATUSES = ("reported", "under_review", "approved", "rejected", "paid", "closed")
CLAIM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("under_review", "rejected", "closed"),
    "under_review": ("approved", "rejected", "closed"),
    "approved": ("paid", "closed"),
    "rejected": ("closed",),
    "paid": ("closed",),
    "closed": (),
}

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


def set_deployment_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, DEPLOYMENT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = deployment_row(store, code)
        entity.check_transition(
            "second-life deployment", code, str(row["status"]), target, DEPLOYMENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            incident = open_critical_incident(store, deployment_id=row["id"])
            if incident is not None:
                raise errors.ConflictError(
                    f"second-life deployment {code} has open critical"
                    f" incident {incident['code']}",
                    code="deployment_incident_open",
                )
            if row["installed_on"] is None:
                extra = {"installed_on": day}
            elif day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"activation {day} precedes installed_on {row['installed_on']}",
                    code="activated_before_installed",
                )
        entity.apply_status_change(
            store,
            actor,
            table="sl_deployments",
            label="second-life deployment",
            row=row,
            target=target,
            transitions=DEPLOYMENT_TRANSITIONS,
            audit_action="sldeployment.status",
            entity="sl_deployment",
            extra=extra,
        )
        if target == "active":
            store.execute(
                "UPDATE sl_modules SET status = 'installed' WHERE status = 'allocated'"
                " AND id IN (SELECT module_id FROM sl_batch_modules WHERE batch_id = ?)",
                (row["batch_id"],),
            )
        return get_deployment(store, code)


from solvara.secondlife_contracts import DISPOSITION_METHODS as DISPOSITION_METHODS  # noqa: E402
from solvara.secondlife_contracts import DISPOSITION_STATUSES as DISPOSITION_STATUSES  # noqa: E402
from solvara.secondlife_contracts import (  # noqa: E402
    DISPOSITION_TRANSITIONS as DISPOSITION_TRANSITIONS,
)
from solvara.secondlife_contracts import INCIDENT_KINDS as INCIDENT_KINDS  # noqa: E402
from solvara.secondlife_contracts import INCIDENT_SEVERITIES as INCIDENT_SEVERITIES  # noqa: E402
from solvara.secondlife_contracts import INCIDENT_STATUSES as INCIDENT_STATUSES  # noqa: E402
from solvara.secondlife_contracts import INCIDENT_TRANSITIONS as INCIDENT_TRANSITIONS  # noqa: E402
from solvara.secondlife_contracts import add_claim as add_claim  # noqa: E402
from solvara.secondlife_contracts import add_contract as add_contract  # noqa: E402
from solvara.secondlife_contracts import add_disposition as add_disposition  # noqa: E402
from solvara.secondlife_contracts import add_incident as add_incident  # noqa: E402
from solvara.secondlife_contracts import add_warranty as add_warranty  # noqa: E402
from solvara.secondlife_contracts import claim_row as claim_row  # noqa: E402
from solvara.secondlife_contracts import contract_row as contract_row  # noqa: E402
from solvara.secondlife_contracts import disposition_row as disposition_row  # noqa: E402
from solvara.secondlife_contracts import get_claim as get_claim  # noqa: E402
from solvara.secondlife_contracts import get_contract as get_contract  # noqa: E402
from solvara.secondlife_contracts import get_disposition as get_disposition  # noqa: E402
from solvara.secondlife_contracts import get_incident as get_incident  # noqa: E402
from solvara.secondlife_contracts import get_warranty as get_warranty  # noqa: E402
from solvara.secondlife_contracts import incident_row as incident_row  # noqa: E402
from solvara.secondlife_contracts import list_claims as list_claims  # noqa: E402
from solvara.secondlife_contracts import list_contracts as list_contracts  # noqa: E402
from solvara.secondlife_contracts import list_dispositions as list_dispositions  # noqa: E402
from solvara.secondlife_contracts import list_incidents as list_incidents  # noqa: E402
from solvara.secondlife_contracts import list_warranties as list_warranties  # noqa: E402
from solvara.secondlife_contracts import present_contract as present_contract  # noqa: E402
from solvara.secondlife_contracts import present_disposition as present_disposition  # noqa: E402
from solvara.secondlife_contracts import present_warranty as present_warranty  # noqa: E402
from solvara.secondlife_contracts import set_claim_status as set_claim_status  # noqa: E402
from solvara.secondlife_contracts import set_contract_status as set_contract_status  # noqa: E402
from solvara.secondlife_contracts import (  # noqa: E402
    set_disposition_status as set_disposition_status,
)
from solvara.secondlife_contracts import set_incident_status as set_incident_status  # noqa: E402
from solvara.secondlife_contracts import set_warranty_status as set_warranty_status  # noqa: E402
from solvara.secondlife_contracts import warranty_row as warranty_row  # noqa: E402
