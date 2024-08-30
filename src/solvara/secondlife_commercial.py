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

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.secondlife_ops import batch_row, batch_totals
from solvara.secondlife_packs import open_critical_incident
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day, whole_months_between
from solvara.units import format_kwh, require_bp, require_non_negative, require_positive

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


def _window(starts_on: str, ends_on: str) -> tuple[str, str]:
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise errors.ValidationError(
            f"ends_on {end} must follow starts_on {start}", code="bad_period"
        )
    return start.isoformat(), end.isoformat()


def _overlap(
    store: Store, table: str, deployment_id: object, start: str, end: str, label: str
) -> None:
    found = store.fetch_one(
        f"SELECT code FROM {table} WHERE deployment_id = ?"  # noqa: S608
        " AND status IN ('draft','active','suspended')"
        " AND starts_on < ? AND ? < ends_on ORDER BY code LIMIT 1",
        (deployment_id, end, start),
    )
    if found is not None:
        raise errors.ConflictError(
            f"{label} {found['code']} already covers part of this window",
            code=f"{label.replace(' ', '_')}_overlap",
        )


_CONTRACT_SELECT = (
    "SELECT sl_contracts.*, sl_deployments.code AS deployment_code,"
    " sl_deployments.status AS deployment_status FROM sl_contracts"
    " JOIN sl_deployments ON sl_deployments.id = sl_contracts.deployment_id"
)
_CONTRACT_SPEC: entity.Spec = (
    "code",
    ("deployment", "deployment_code"),
    "kind",
    "counterparty",
    "starts_on",
    "ends_on",
    "price_cents",
    entity.cents_field("price_usd", "price_cents"),
    "deposit_cents",
    entity.cents_field("deposit_usd", "deposit_cents"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
contract_row = entity.row_lookup(_CONTRACT_SELECT, "sl_contracts", "second-life contract")


def present_contract(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CONTRACT_SPEC)
    months = whole_months_between(parse_day(str(row["starts_on"])), parse_day(str(row["ends_on"])))
    presented["term_months"] = months
    presented["total_value_cents"] = (
        int(row["price_cents"]) if row["kind"] == "sale" else int(row["price_cents"]) * months
    )
    return presented


get_contract = entity.derived_presenter(contract_row, present_contract)
list_contracts = entity.presenting_lister(
    "list_contracts",
    _CONTRACT_SELECT,
    _CONTRACT_SPEC,
    "sl_contracts.starts_on, sl_contracts.code",
    (
        ("deployment_code", "sl_deployments.code", validate.optional_code),
        ("status", "sl_contracts.status", validate.choice_filter(CONTRACT_STATUSES, "status")),
        ("kind", "sl_contracts.kind", validate.choice_filter(CONTRACT_KINDS, "kind")),
    ),
    get_contract,
)


def add_contract(
    store: Store,
    actor: str,
    *,
    code: str,
    deployment_code: str,
    kind: str,
    counterparty: str,
    starts_on: str,
    ends_on: str,
    price_cents: int,
    deposit_cents: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CONTRACT_KINDS, "kind")
    counterparty = validate.require_name(counterparty, "counterparty")
    start, end = _window(starts_on, ends_on)
    require_positive(price_cents, "price")
    require_non_negative(deposit_cents, "deposit")
    if kind == "lease" and whole_months_between(parse_day(start), parse_day(end)) < 1:
        raise errors.ValidationError(
            "lease term must cover at least one whole month", code="lease_term_too_short"
        )
    cap = price_cents if kind == "sale" else 6 * price_cents
    if deposit_cents > cap:
        raise errors.ValidationError(
            f"deposit {deposit_cents} cents exceeds cap {cap} cents",
            code="deposit_exceeds_cap",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        deployment = deployment_row(store, deployment_code)
        if deployment["status"] in ("decommissioned", "returned"):
            raise errors.ConflictError(
                f"second-life deployment {deployment_code} is {deployment['status']}",
                code="deployment_closed",
            )
        _overlap(store, "sl_contracts", deployment["id"], start, end, "contract")
        return entity.create_row(
            store,
            actor,
            table="sl_contracts",
            label="second-life contract",
            values={
                "code": code,
                "deployment_id": deployment["id"],
                "kind": kind,
                "counterparty": counterparty,
                "starts_on": start,
                "ends_on": end,
                "price_cents": price_cents,
                "deposit_cents": deposit_cents,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="slcontract.add",
            entity="sl_contract",
            detail=f"{kind} contract on {deployment_code}",
            present_row=lambda s, c: get_contract(s, c),
        )


def _live_deployment_guard(label: str) -> Callable[[Store, str, str], Callable[[Row], None]]:
    def factory(_store: Store, code: str, target: str) -> Callable[[Row], None]:
        def guard(row: Row) -> None:
            if target == "active" and row["deployment_status"] in (
                "decommissioned",
                "returned",
            ):
                raise errors.ConflictError(
                    f"{label} {code} deployment is {row['deployment_status']}",
                    code="deployment_closed",
                )

        return guard

    return factory


set_contract_status = entity.status_setter(
    CONTRACT_STATUSES,
    table="sl_contracts",
    label="second-life contract",
    lookup=contract_row,
    transitions=CONTRACT_TRANSITIONS,
    audit_action="slcontract.status",
    entity="sl_contract",
    get_one=get_contract,
    guard_factory=_live_deployment_guard("second-life contract"),
    expires_on=lambda row: str(row["ends_on"]),
)

# Warranties and claims live in secondlife_warranty (split at the
# warranty seam) and are re-exported here for existing callers.
from solvara.secondlife_warranty import (  # noqa: E402
    WARRANTY_STATUSES as WARRANTY_STATUSES,
)
from solvara.secondlife_warranty import (  # noqa: E402
    WARRANTY_TRANSITIONS as WARRANTY_TRANSITIONS,
)
from solvara.secondlife_warranty import (  # noqa: E402
    CLAIM_KINDS as CLAIM_KINDS,
)
from solvara.secondlife_warranty import (  # noqa: E402
    CLAIM_STATUSES as CLAIM_STATUSES,
)
from solvara.secondlife_warranty import (  # noqa: E402
    CLAIM_TRANSITIONS as CLAIM_TRANSITIONS,
)
from solvara.secondlife_warranty import (  # noqa: E402
    add_claim as add_claim,
)
from solvara.secondlife_warranty import (  # noqa: E402
    add_warranty as add_warranty,
)
from solvara.secondlife_warranty import (  # noqa: E402
    claim_row as claim_row,
)
from solvara.secondlife_warranty import (  # noqa: E402
    get_claim as get_claim,
)
from solvara.secondlife_warranty import (  # noqa: E402
    get_warranty as get_warranty,
)
from solvara.secondlife_warranty import (  # noqa: E402
    list_claims as list_claims,
)
from solvara.secondlife_warranty import (  # noqa: E402
    list_warranties as list_warranties,
)
from solvara.secondlife_warranty import (  # noqa: E402
    present_warranty as present_warranty,
)
from solvara.secondlife_warranty import (  # noqa: E402
    set_claim_status as set_claim_status,
)
from solvara.secondlife_warranty import (  # noqa: E402
    set_warranty_status as set_warranty_status,
)
from solvara.secondlife_warranty import (  # noqa: E402
    warranty_row as warranty_row,
)


# Incidents and dispositions live in secondlife_outcomes (split at
# the aftercare seam) and are re-exported here for existing callers.
from solvara.secondlife_outcomes import (  # noqa: E402
    DISPOSITION_METHODS as DISPOSITION_METHODS,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    DISPOSITION_STATUSES as DISPOSITION_STATUSES,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    DISPOSITION_TRANSITIONS as DISPOSITION_TRANSITIONS,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    INCIDENT_KINDS as INCIDENT_KINDS,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    INCIDENT_SEVERITIES as INCIDENT_SEVERITIES,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    INCIDENT_STATUSES as INCIDENT_STATUSES,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    INCIDENT_TRANSITIONS as INCIDENT_TRANSITIONS,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    add_disposition as add_disposition,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    add_incident as add_incident,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    disposition_row as disposition_row,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    get_disposition as get_disposition,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    get_incident as get_incident,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    incident_row as incident_row,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    list_dispositions as list_dispositions,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    list_incidents as list_incidents,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    present_disposition as present_disposition,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    set_disposition_status as set_disposition_status,
)
from solvara.secondlife_outcomes import (  # noqa: E402
    set_incident_status as set_incident_status,
)
