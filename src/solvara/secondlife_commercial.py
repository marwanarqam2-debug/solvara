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

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, sqlident, validate
from solvara.render import Payload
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
from solvara.secondlife_packs import open_critical_incident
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
from solvara.timeutil import day_or_today, parse_day, whole_months_between
from solvara.units import require_non_negative, require_positive

from solvara.secondlife_commercial_records import (
    DEPLOYMENT_STATUSES as DEPLOYMENT_STATUSES,
    DEPLOYMENT_TRANSITIONS as DEPLOYMENT_TRANSITIONS,
    CONTRACT_KINDS as CONTRACT_KINDS,
    CONTRACT_STATUSES as CONTRACT_STATUSES,
    CONTRACT_TRANSITIONS as CONTRACT_TRANSITIONS,
    _DEPLOYMENT_SELECT as _DEPLOYMENT_SELECT,
    _DEPLOYMENT_SPEC as _DEPLOYMENT_SPEC,
    deployment_row as deployment_row,
    present_deployment as present_deployment,
    get_deployment as get_deployment,
    list_deployments as list_deployments,
    add_deployment as add_deployment,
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
    statuses = ("draft", "active", "suspended")
    found = store.fetch_one(
        sqlident.overlap_code_sql(
            table,
            "deployment_id",
            statuses,
            allowed_tables=("sl_contracts", "sl_warranties"),
        ),
        (deployment_id, *statuses, end, start),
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


def get_contract(store: Store, code: str) -> Payload:
    """One contract presented from its canonical row lookup."""
    return present_contract(store, contract_row(store, code))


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
# Incidents and dispositions live in secondlife_outcomes (split at
# the aftercare seam) and are re-exported here for existing callers.
