"""Corporate renewable PPA procurement: buyers and contracts.

The buyer side of procurement, distinct from the seller-side PPA
terms in ``ppa.py``: a corporate buyer declares its annual load and
24/7 carbon-free-energy (CFE) target, then signs physical PPAs
(delivery in the buyer's own region) or virtual PPAs (a contract
for difference settled against a market price, any region).
Contracted annual volume may not exceed a year at contracted
capacity, and a contract that promises additionality cannot
activate until verified evidence exists (``cppa_matching``).
Nothing is clamped: an impossible contract is refused whole.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_positive

from solvara.cppa_records import (
    SECTORS as SECTORS,
    BUYER_STATUSES as BUYER_STATUSES,
    BUYER_TRANSITIONS as BUYER_TRANSITIONS,
    CONTRACT_KINDS as CONTRACT_KINDS,
    TECHNOLOGIES as TECHNOLOGIES,
    CONTRACT_STATUSES as CONTRACT_STATUSES,
    CONTRACT_TRANSITIONS as CONTRACT_TRANSITIONS,
    MIN_TERM_DAYS as MIN_TERM_DAYS,
    require_region as require_region,
    _BUYER_SELECT as _BUYER_SELECT,
    _BUYER_SPEC as _BUYER_SPEC,
    buyer_row as buyer_row,
    require_live_buyer as require_live_buyer,
    verified_totals as verified_totals,
    present_buyer as present_buyer,
    get_buyer as get_buyer,
    list_buyers as list_buyers,
    add_buyer as add_buyer,
    _buyer_guard as _buyer_guard,
    set_buyer_status as set_buyer_status,
)


_CONTRACT_SELECT = (
    "SELECT cpp_contracts.*, cpp_buyers.code AS buyer_code,"
    " cpp_buyers.status AS buyer_status, cpp_buyers.region AS buyer_region"
    " FROM cpp_contracts JOIN cpp_buyers ON cpp_buyers.id = cpp_contracts.buyer_id"
)
_CONTRACT_SPEC: entity.Spec = (
    "code",
    ("buyer", "buyer_code"),
    "seller",
    "kind",
    "technology",
    "region",
    "signed_on",
    "starts_on",
    "ends_on",
    "capacity_w",
    entity.kw_field("capacity_kw", "capacity_w"),
    "annual_volume_wh",
    entity.kwh_field("annual_volume_kwh", "annual_volume_wh"),
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "escalation_bp",
    entity.bp_field("escalation_percent", "escalation_bp"),
    entity.bool_field("rec_included"),
    entity.bool_field("additionality_required"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
contract_row = entity.row_lookup(_CONTRACT_SELECT, "cpp_contracts", "corporate PPA contract")
require_live_contract = entity.status_guard(
    contract_row,
    "corporate PPA contract",
    forbidden={
        "expired": ("contract_expired", "has expired"),
        "terminated": ("contract_terminated", "is terminated"),
    },
)
require_active_contract = entity.status_guard(
    contract_row,
    "corporate PPA contract",
    forbidden={
        "expired": ("contract_expired", "has expired"),
        "terminated": ("contract_terminated", "is terminated"),
    },
    required=("active", "contract_not_active", "; this needs an active contract"),
)


def term_days(row: Row) -> int:
    return (parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))).days


def present_contract(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CONTRACT_SPEC)
    hours = verified_totals(store, row["id"])
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM cpp_evidence WHERE contract_id = ?"
            "   AND status = 'verified') AS verified_evidence,"
            " (SELECT COALESCE(SUM(serial_end - serial_start + 1), 0)"
            "   FROM cpp_recs WHERE contract_id = ?"
            "   AND status IN ('issued','held','retired')) AS recs_held,"
            " (SELECT COALESCE(SUM(serial_end - serial_start + 1), 0)"
            "   FROM cpp_recs WHERE contract_id = ? AND status = 'retired')"
            "   AS recs_retired,"
            " (SELECT COUNT(*) FROM cpp_settlements WHERE contract_id = ?"
            "   AND status = 'draft') AS draft_settlements,"
            " (SELECT COALESCE(SUM(amount_cents), 0) FROM cpp_settlements"
            "   WHERE contract_id = ? AND status IN ('confirmed','settled'))"
            "   AS settled_cents",
            (row["id"],) * 5,
        )
    )
    presented.update(entity.int_totals(totals, "verified_evidence", "recs_held", "recs_retired"))
    presented.update(entity.int_totals(totals, "draft_settlements"))
    presented["confirmed_settlement_cents"] = int(totals["settled_cents"])
    presented["term_days"] = term_days(row)
    presented["capacity_factor_bp"] = ratio_bp(
        int(row["annual_volume_wh"]), int(row["capacity_w"]) * 8760
    )
    presented["verified_hours"] = int(hours["hours"])
    presented["verified_load_wh"] = int(hours["load_wh"])
    presented["verified_generation_wh"] = int(hours["generation_wh"])
    presented["verified_matched_wh"] = int(hours["matched_wh"])
    presented["cfe_bp"] = ratio_bp(int(hours["matched_wh"]), int(hours["load_wh"]))
    return presented


get_contract = entity.derived_presenter(contract_row, present_contract)
list_contracts = entity.presenting_lister(
    "list_contracts",
    _CONTRACT_SELECT,
    _CONTRACT_SPEC,
    "cpp_contracts.code",
    (
        ("buyer_code", "cpp_buyers.code", validate.optional_code),
        ("status", "cpp_contracts.status", validate.choice_filter(CONTRACT_STATUSES, "status")),
        ("kind", "cpp_contracts.kind", validate.choice_filter(CONTRACT_KINDS, "kind")),
        (
            "technology",
            "cpp_contracts.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
    get_contract,
)


def add_contract(
    store: Store,
    actor: str,
    *,
    code: str,
    buyer_code: str,
    seller: str,
    kind: str,
    technology: str,
    region: str,
    signed_on: str,
    starts_on: str,
    ends_on: str,
    capacity_w: int,
    annual_volume_wh: int,
    price_micro_cents_per_kwh: int,
    escalation_bp: int,
    rec_included: bool,
    additionality_required: bool,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    seller = validate.require_name(seller, "seller")
    kind = validate.require_choice(kind, CONTRACT_KINDS, "kind")
    technology = validate.require_choice(technology, TECHNOLOGIES, "technology")
    region = require_region(region)
    signed = parse_day(signed_on, "signed_on")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if signed > starts:
        raise errors.ValidationError(
            "signed_on must not follow starts_on", code="signed_after_start"
        )
    if ends <= starts:
        raise errors.ValidationError("ends_on must follow starts_on", code="bad_term")
    if (ends - starts).days < MIN_TERM_DAYS:
        raise errors.ValidationError(
            f"a corporate PPA term must be at least {MIN_TERM_DAYS} days", code="term_too_short"
        )
    require_positive(capacity_w, "capacity")
    require_positive(annual_volume_wh, "annual_volume")
    if annual_volume_wh > capacity_w * 8760:
        raise errors.ValidationError(
            "annual_volume exceeds a year at contracted capacity",
            code="volume_exceeds_capacity",
        )
    require_positive(price_micro_cents_per_kwh, "price")
    if not 0 <= escalation_bp <= 2000:
        raise errors.ValidationError(
            "escalation must be between 0% and 20%", code="escalation_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        buyer = require_live_buyer(store, buyer_code)
        if kind == "physical" and region != buyer["region"]:
            raise errors.ConflictError(
                f"physical PPA {code} delivers in {region} but buyer {buyer_code}"
                f" loads in {buyer['region']}; use a virtual PPA across regions",
                code="physical_region_mismatch",
            )
        return entity.create_row(
            store,
            actor,
            table="cpp_contracts",
            label="corporate PPA contract",
            values={
                "code": code,
                "buyer_id": buyer["id"],
                "seller": seller,
                "kind": kind,
                "technology": technology,
                "region": region,
                "signed_on": signed.isoformat(),
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "capacity_w": capacity_w,
                "annual_volume_wh": annual_volume_wh,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "escalation_bp": escalation_bp,
                "rec_included": int(rec_included),
                "additionality_required": int(additionality_required),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="cppacontract.add",
            entity="cpp_contract",
            detail=f"{kind} {technology} PPA for {buyer_code}",
            present_row=lambda s, c: get_contract(s, c),
        )


def _contract_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            if row["buyer_status"] != "active":
                raise errors.ConflictError(
                    f"corporate PPA contract {code} buyer is {row['buyer_status']};"
                    " activation needs an active buyer",
                    code="buyer_not_active",
                )
            if row["additionality_required"]:
                evidence = store.fetch_one(
                    "SELECT code FROM cpp_evidence WHERE contract_id = ?"
                    " AND status = 'verified' LIMIT 1",
                    (row["id"],),
                )
                if evidence is None:
                    raise errors.ConflictError(
                        f"corporate PPA contract {code} promises additionality but"
                        " has no verified evidence",
                        code="additionality_unproven",
                    )
        if target == "terminated":
            draft = store.fetch_one(
                "SELECT code FROM cpp_settlements WHERE contract_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if draft is not None:
                raise errors.ConflictError(
                    f"corporate PPA contract {code} still has draft settlement" f" {draft['code']}",
                    code="contract_draft_settlements",
                )

    return guard


set_contract_status = entity.status_setter(
    CONTRACT_STATUSES,
    table="cpp_contracts",
    label="corporate PPA contract",
    lookup=contract_row,
    transitions=CONTRACT_TRANSITIONS,
    audit_action="cppacontract.status",
    entity="cpp_contract",
    get_one=get_contract,
    guard_factory=_contract_guard,
    expires_on="ends_on",
)
