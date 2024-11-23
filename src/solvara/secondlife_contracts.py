"""Second-life contracts, warranties and claims.

Split from secondlife_commercial at the commercial-paper seam:
deployments stay there; sale/lease contracts, warranties and
bounded warranty claims live here and are re-exported from
secondlife_commercial so existing callers keep one import surface.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, sqlident, validate
from solvara.render import Payload
from solvara.secondlife_claims import (
    CLAIM_KINDS as CLAIM_KINDS,
    CLAIM_STATUSES as CLAIM_STATUSES,
    CLAIM_TRANSITIONS as CLAIM_TRANSITIONS,
    _paid_claims_cents as _paid_claims_cents,
    add_claim as add_claim,
    claim_row as claim_row,
    get_claim as get_claim,
    list_claims as list_claims,
    set_claim_status as set_claim_status,
)
from solvara.secondlife_commercial import deployment_row
from solvara.store import Row, Store
from solvara.timeutil import parse_day, whole_months_between
from solvara.units import require_bp, require_non_negative, require_positive

CONTRACT_KINDS = ("sale", "lease")
CONTRACT_STATUSES = entity.DRAFT_STATUSES
CONTRACT_TRANSITIONS = entity.DRAFT_LIFECYCLE
WARRANTY_STATUSES = CONTRACT_STATUSES
WARRANTY_TRANSITIONS = entity.DRAFT_LIFECYCLE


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

_WARRANTY_SELECT = (
    "SELECT sl_warranties.*, sl_deployments.code AS deployment_code,"
    " sl_deployments.status AS deployment_status FROM sl_warranties"
    " JOIN sl_deployments ON sl_deployments.id = sl_warranties.deployment_id"
)
_WARRANTY_SPEC: entity.Spec = (
    "code",
    ("deployment", "deployment_code"),
    "provider",
    "starts_on",
    "ends_on",
    "coverage_bp",
    entity.bp_field("coverage_percent", "coverage_bp"),
    "capacity_floor_bp",
    entity.bp_field("capacity_floor_percent", "capacity_floor_bp"),
    "claim_limit_cents",
    entity.cents_field("claim_limit_usd", "claim_limit_cents"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
warranty_row = entity.row_lookup(_WARRANTY_SELECT, "sl_warranties", "second-life warranty")


def present_warranty(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WARRANTY_SPEC)
    paid = _paid_claims_cents(store, row["id"])
    presented["paid_claims_cents"] = paid
    presented["remaining_claim_cents"] = int(row["claim_limit_cents"]) - paid
    counts = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS open_claims FROM sl_warranty_claims"
            " WHERE warranty_id = ? AND status IN ('reported','under_review','approved')",
            (row["id"],),
        )
    )
    presented["open_claim_count"] = int(counts["open_claims"])
    return presented


get_warranty = entity.derived_presenter(warranty_row, present_warranty)
list_warranties = entity.presenting_lister(
    "list_warranties",
    _WARRANTY_SELECT,
    _WARRANTY_SPEC,
    "sl_warranties.ends_on, sl_warranties.code",
    (
        ("deployment_code", "sl_deployments.code", validate.optional_code),
        ("status", "sl_warranties.status", validate.choice_filter(WARRANTY_STATUSES, "status")),
    ),
    get_warranty,
)


def add_warranty(
    store: Store,
    actor: str,
    *,
    code: str,
    deployment_code: str,
    provider: str,
    starts_on: str,
    ends_on: str,
    coverage_bp: int,
    capacity_floor_bp: int,
    claim_limit_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    provider = validate.require_name(provider, "provider")
    start, end = _window(starts_on, ends_on)
    require_bp(coverage_bp, "coverage", code="coverage_out_of_range", positive=True)
    require_bp(
        capacity_floor_bp, "capacity_floor", code="capacity_floor_out_of_range", positive=True
    )
    require_positive(claim_limit_cents, "claim_limit")
    note = validate.optional_text(note, "note")
    with store.transaction():
        deployment = deployment_row(store, deployment_code)
        if deployment["status"] in ("decommissioned", "returned"):
            raise errors.ConflictError(
                f"second-life deployment {deployment_code} is {deployment['status']}",
                code="deployment_closed",
            )
        _overlap(store, "sl_warranties", deployment["id"], start, end, "warranty")
        return entity.create_row(
            store,
            actor,
            table="sl_warranties",
            label="second-life warranty",
            values={
                "code": code,
                "deployment_id": deployment["id"],
                "provider": provider,
                "starts_on": start,
                "ends_on": end,
                "coverage_bp": coverage_bp,
                "capacity_floor_bp": capacity_floor_bp,
                "claim_limit_cents": claim_limit_cents,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="slwarranty.add",
            entity="sl_warranty",
            detail=f"warranty on {deployment_code} by {provider}",
            present_row=lambda s, c: get_warranty(s, c),
        )


set_warranty_status = entity.status_setter(
    WARRANTY_STATUSES,
    table="sl_warranties",
    label="second-life warranty",
    lookup=warranty_row,
    transitions=WARRANTY_TRANSITIONS,
    audit_action="slwarranty.status",
    entity="sl_warranty",
    get_one=get_warranty,
    guard_factory=_live_deployment_guard("second-life warranty"),
    expires_on=lambda row: str(row["ends_on"]),
)
