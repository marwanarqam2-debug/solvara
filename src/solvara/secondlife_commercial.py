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
INCIDENT_KINDS = ("thermal", "swelling", "leak", "short_circuit", "fire", "mechanical")
INCIDENT_SEVERITIES = ("minor", "major", "critical")
INCIDENT_STATUSES = ("reported", "investigating", "contained", "resolved", "closed")
INCIDENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating", "contained"),
    "investigating": ("contained", "resolved"),
    "contained": ("resolved",),
    "resolved": ("closed",),
    "closed": (),
}
DISPOSITION_METHODS = ("recycling", "energy_recovery", "hazardous_disposal")
DISPOSITION_STATUSES = ("draft", "confirmed", "void")
DISPOSITION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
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


def _paid_claims_cents(store: Store, warranty_id: object) -> int:
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(claimed_cents), 0) AS paid FROM sl_warranty_claims"
            " WHERE warranty_id = ? AND status = 'paid'",
            (warranty_id,),
        )
    )
    return int(row["paid"])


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

_CLAIM_SELECT = (
    "SELECT sl_warranty_claims.*, sl_warranties.code AS warranty_code,"
    " sl_warranties.status AS warranty_status,"
    " sl_warranties.starts_on AS warranty_starts_on,"
    " sl_warranties.ends_on AS warranty_ends_on,"
    " sl_warranties.capacity_floor_bp AS capacity_floor_bp,"
    " sl_warranties.claim_limit_cents AS claim_limit_cents,"
    " sl_deployments.code AS deployment_code FROM sl_warranty_claims"
    " JOIN sl_warranties ON sl_warranties.id = sl_warranty_claims.warranty_id"
    " JOIN sl_deployments ON sl_deployments.id = sl_warranties.deployment_id"
)
_CLAIM_SPEC: entity.Spec = (
    "code",
    ("warranty", "warranty_code"),
    ("deployment", "deployment_code"),
    "kind",
    "claimed_on",
    "measured_soh_bp",
    entity.bp_field("measured_soh_percent", "measured_soh_bp"),
    "capacity_floor_bp",
    "claimed_cents",
    entity.cents_field("claimed_usd", "claimed_cents"),
    "status",
    "created_by",
    "decided_by",
    "decided_on",
    "paid_on",
    *entity.SPEC_TAIL,
)
claim_row = entity.row_lookup(_CLAIM_SELECT, "sl_warranty_claims", "warranty claim")
get_claim = entity.presenter(claim_row, _CLAIM_SPEC)
list_claims = entity.lister(
    "list_claims",
    _CLAIM_SELECT,
    _CLAIM_SPEC,
    "sl_warranty_claims.claimed_on, sl_warranty_claims.code",
    (
        ("warranty_code", "sl_warranties.code", validate.optional_code),
        ("deployment_code", "sl_deployments.code", validate.optional_code),
        ("status", "sl_warranty_claims.status", validate.choice_filter(CLAIM_STATUSES, "status")),
        ("kind", "sl_warranty_claims.kind", validate.choice_filter(CLAIM_KINDS, "kind")),
    ),
)


def add_claim(
    store: Store,
    actor: str,
    *,
    code: str,
    warranty_code: str,
    kind: str,
    claimed_on: str,
    measured_soh_bp: int,
    claimed_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CLAIM_KINDS, "kind")
    day = parse_day(claimed_on, "claimed_on").isoformat()
    require_bp(measured_soh_bp, "measured_soh", code="measured_soh_out_of_range")
    require_positive(claimed_cents, "claimed")
    note = validate.optional_text(note, "note")
    with store.transaction():
        warranty = warranty_row(store, warranty_code)
        if warranty["status"] != "active":
            raise errors.ConflictError(
                f"second-life warranty {warranty_code} is {warranty['status']};"
                " claims need an active warranty",
                code="warranty_not_active",
            )
        if not str(warranty["starts_on"]) <= day < str(warranty["ends_on"]):
            raise errors.ValidationError(
                f"claimed_on {day} is outside warranty window"
                f" {warranty['starts_on']}..{warranty['ends_on']}",
                code="claim_outside_warranty",
            )
        if kind == "capacity_shortfall" and measured_soh_bp >= int(warranty["capacity_floor_bp"]):
            raise errors.ValidationError(
                f"measured SoH {measured_soh_bp} bp is not below warranted"
                f" floor {warranty['capacity_floor_bp']} bp",
                code="claim_not_below_floor",
            )
        remaining = int(warranty["claim_limit_cents"]) - _paid_claims_cents(store, warranty["id"])
        if claimed_cents > remaining:
            raise errors.ValidationError(
                f"claimed {claimed_cents} cents exceeds remaining limit {remaining} cents",
                code="claim_exceeds_limit",
            )
        return entity.create_row(
            store,
            actor,
            table="sl_warranty_claims",
            label="warranty claim",
            values={
                "code": code,
                "warranty_id": warranty["id"],
                "kind": kind,
                "claimed_on": day,
                "measured_soh_bp": measured_soh_bp,
                "claimed_cents": claimed_cents,
                "status": "reported",
                "created_by": actor,
                "decided_by": None,
                "decided_on": None,
                "paid_on": None,
                "note": note,
            },
            audit_action="slclaim.add",
            entity="sl_warranty_claim",
            detail=f"{kind} claim on {warranty_code}",
            present_row=lambda s, c: get_claim(s, c),
        )


def set_claim_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CLAIM_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = claim_row(store, code)
        entity.check_transition(
            "warranty claim", code, str(row["status"]), target, CLAIM_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("approved", "rejected"):
            entity.second_person(
                row, "created_by", actor, "warranty claim", code, "reported", "decide it"
            )
            if day < str(row["claimed_on"]):
                raise errors.ValidationError(
                    f"decided_on {day} precedes claimed_on {row['claimed_on']}",
                    code="decided_before_claimed",
                )
            extra = {"decided_by": actor, "decided_on": day}
        if target == "paid":
            if day < str(row["claimed_on"]):
                raise errors.ValidationError(
                    f"paid_on {day} precedes claimed_on {row['claimed_on']}",
                    code="paid_before_claimed",
                )
            remaining = int(row["claim_limit_cents"]) - _paid_claims_cents(
                store, row["warranty_id"]
            )
            if int(row["claimed_cents"]) > remaining:
                raise errors.ConflictError(
                    f"warranty claim {code} {row['claimed_cents']} cents exceeds"
                    f" remaining limit {remaining} cents",
                    code="claim_exceeds_limit",
                )
            extra = {"paid_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="sl_warranty_claims",
            label="warranty claim",
            row=row,
            target=target,
            transitions=CLAIM_TRANSITIONS,
            audit_action="slclaim.status",
            entity="sl_warranty_claim",
            extra=extra,
        )
        return get_claim(store, code)


_INCIDENT_SELECT = (
    "SELECT sl_incidents.*, sl_packs.code AS pack_code,"
    " sl_deployments.code AS deployment_code FROM sl_incidents"
    " LEFT JOIN sl_packs ON sl_packs.id = sl_incidents.pack_id"
    " LEFT JOIN sl_deployments ON sl_deployments.id = sl_incidents.deployment_id"
)
_INCIDENT_SPEC: entity.Spec = (
    "code",
    ("pack", "pack_code"),
    ("deployment", "deployment_code"),
    "kind",
    "severity",
    "detected_on",
    "status",
    "contained_on",
    "closed_by",
    "closed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
incident_row = entity.row_lookup(_INCIDENT_SELECT, "sl_incidents", "safety incident")
get_incident = entity.presenter(incident_row, _INCIDENT_SPEC)
list_incidents = entity.lister(
    "list_incidents",
    _INCIDENT_SELECT,
    _INCIDENT_SPEC,
    "sl_incidents.detected_on, sl_incidents.code",
    (
        ("pack_code", "sl_packs.code", validate.optional_code),
        ("deployment_code", "sl_deployments.code", validate.optional_code),
        ("status", "sl_incidents.status", validate.choice_filter(INCIDENT_STATUSES, "status")),
        (
            "severity",
            "sl_incidents.severity",
            validate.choice_filter(INCIDENT_SEVERITIES, "severity"),
        ),
        ("kind", "sl_incidents.kind", validate.choice_filter(INCIDENT_KINDS, "kind")),
    ),
)


def add_incident(
    store: Store,
    actor: str,
    *,
    code: str,
    pack_code: str | None = None,
    deployment_code: str | None = None,
    kind: str,
    severity: str,
    detected_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, INCIDENT_KINDS, "kind")
    severity = validate.require_choice(severity, INCIDENT_SEVERITIES, "severity")
    day = parse_day(detected_on, "detected_on").isoformat()
    if bool(pack_code) == bool(deployment_code):
        raise errors.ValidationError(
            "exactly one of pack or deployment must be named",
            code="incident_scope_required",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        pack_id = deployment_id = None
        scope = ""
        if pack_code:
            from solvara.secondlife_packs import pack_row

            pack = pack_row(store, pack_code)
            if day < str(pack["received_on"]):
                raise errors.ValidationError(
                    f"detected_on {day} precedes pack received_on {pack['received_on']}",
                    code="detected_before_received",
                )
            pack_id, scope = pack["id"], f"pack {pack_code}"
        else:
            deployment = deployment_row(store, str(deployment_code))
            deployment_id, scope = deployment["id"], f"deployment {deployment_code}"
        return entity.create_row(
            store,
            actor,
            table="sl_incidents",
            label="safety incident",
            values={
                "code": code,
                "pack_id": pack_id,
                "deployment_id": deployment_id,
                "kind": kind,
                "severity": severity,
                "detected_on": day,
                "status": "reported",
                "contained_on": None,
                "closed_by": None,
                "closed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="slincident.add",
            entity="sl_incident",
            detail=f"{severity} {kind} incident on {scope}",
            present_row=lambda s, c: get_incident(s, c),
        )


def set_incident_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, INCIDENT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = incident_row(store, code)
        entity.check_transition(
            "safety incident", code, str(row["status"]), target, INCIDENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("contained", "closed") and day < str(row["detected_on"]):
            raise errors.ValidationError(
                f"{target}_on {day} precedes detected_on {row['detected_on']}",
                code="incident_date_before_detected",
            )
        if target == "contained":
            extra = {"contained_on": day}
        if target == "closed":
            entity.second_person(
                row, "created_by", actor, "safety incident", code, "reported", "close it"
            )
            extra = {"closed_by": actor, "closed_on": day}
            if row["contained_on"] is None:
                extra["contained_on"] = day
        entity.apply_status_change(
            store,
            actor,
            table="sl_incidents",
            label="safety incident",
            row=row,
            target=target,
            transitions=INCIDENT_TRANSITIONS,
            audit_action="slincident.status",
            entity="sl_incident",
            extra=extra,
        )
        return get_incident(store, code)


_DISPOSITION_SELECT = (
    "SELECT sl_dispositions.*, sl_packs.code AS pack_code,"
    " sl_packs.status AS pack_status FROM sl_dispositions"
    " JOIN sl_packs ON sl_packs.id = sl_dispositions.pack_id"
)
_DISPOSITION_SPEC: entity.Spec = (
    "code",
    ("pack", "pack_code"),
    "method",
    "occurred_on",
    "mass_grams",
    entity.kg_field("mass_kg", "mass_grams"),
    "recovered_bp",
    entity.bp_field("recovered_percent", "recovered_bp"),
    "proceeds_cents",
    entity.cents_field("proceeds_usd", "proceeds_cents"),
    "cost_cents",
    entity.cents_field("cost_usd", "cost_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
disposition_row = entity.row_lookup(_DISPOSITION_SELECT, "sl_dispositions", "pack disposition")


def present_disposition(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DISPOSITION_SPEC)
    presented["net_cents"] = int(row["proceeds_cents"]) - int(row["cost_cents"])
    presented["recovered_grams"] = int(row["mass_grams"]) * int(row["recovered_bp"]) // 10000
    return presented


get_disposition = entity.derived_presenter(disposition_row, present_disposition)
list_dispositions = entity.presenting_lister(
    "list_dispositions",
    _DISPOSITION_SELECT,
    _DISPOSITION_SPEC,
    "sl_dispositions.occurred_on, sl_dispositions.code",
    (
        ("pack_code", "sl_packs.code", validate.optional_code),
        (
            "status",
            "sl_dispositions.status",
            validate.choice_filter(DISPOSITION_STATUSES, "status"),
        ),
        ("method", "sl_dispositions.method", validate.choice_filter(DISPOSITION_METHODS, "method")),
    ),
    get_disposition,
)


def add_disposition(
    store: Store,
    actor: str,
    *,
    code: str,
    pack_code: str,
    method: str,
    occurred_on: str,
    mass_grams: int,
    recovered_bp: int,
    proceeds_cents: int,
    cost_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, DISPOSITION_METHODS, "method")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    require_positive(mass_grams, "mass")
    require_bp(recovered_bp, "recovered", code="recovered_out_of_range")
    if method != "recycling" and recovered_bp:
        raise errors.ValidationError(
            f"{method} recovers no material; recovered must be 0%",
            code="recovered_not_recycling",
        )
    require_non_negative(proceeds_cents, "proceeds")
    require_non_negative(cost_cents, "cost")
    note = validate.optional_text(note, "note")
    with store.transaction():
        from solvara.secondlife_packs import pack_row

        pack = pack_row(store, pack_code)
        if pack["status"] in ("repurposing", "repurposed", "recycled"):
            raise errors.ConflictError(
                f"retired pack {pack_code} is {pack['status']}; disposition is closed",
                code="pack_disposition_closed",
            )
        if day < str(pack["received_on"]):
            raise errors.ValidationError(
                f"occurred_on {day} precedes received_on {pack['received_on']}",
                code="disposition_before_received",
            )
        draft = store.fetch_one(
            "SELECT code FROM sl_dispositions WHERE pack_id = ?"
            " AND status = 'draft' ORDER BY code LIMIT 1",
            (pack["id"],),
        )
        if draft is not None:
            raise errors.ConflictError(
                f"retired pack {pack_code} already has draft disposition {draft['code']}",
                code="disposition_draft_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="sl_dispositions",
            label="pack disposition",
            values={
                "code": code,
                "pack_id": pack["id"],
                "method": method,
                "occurred_on": day,
                "mass_grams": mass_grams,
                "recovered_bp": recovered_bp,
                "proceeds_cents": proceeds_cents,
                "cost_cents": cost_cents,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="sldisposition.add",
            entity="sl_disposition",
            detail=f"{method} disposition of {pack_code}",
            present_row=lambda s, c: get_disposition(s, c),
        )


def set_disposition_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, recycles the pack) / void."""
    target = validate.require_choice(status, DISPOSITION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = disposition_row(store, code)
        entity.check_transition(
            "pack disposition", code, str(row["status"]), target, DISPOSITION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.second_person(
                row, "created_by", actor, "pack disposition", code, "recorded", "confirm it"
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on {row['occurred_on']}",
                    code="confirmed_before_occurred",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="sl_dispositions",
            label="pack disposition",
            row=row,
            target=target,
            transitions=DISPOSITION_TRANSITIONS,
            audit_action="sldisposition.status",
            entity="sl_disposition",
            extra=extra,
        )
        if target == "confirmed":
            store.execute("UPDATE sl_packs SET status = 'recycled' WHERE id = ?", (row["pack_id"],))
            store.execute(
                "UPDATE sl_modules SET status = 'recycled' WHERE pack_id = ?"
                " AND status IN ('harvested','testing','passed','failed')",
                (row["pack_id"],),
            )
            store.audit(
                actor,
                "slpack.status",
                "sl_pack",
                str(row["pack_code"]),
                f"{row['pack_status']}->recycled",
            )
        return get_disposition(store, code)
