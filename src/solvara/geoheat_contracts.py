"""Heat contracts and daily heat deliveries.

A contract reserves thermal capacity on one load over an exact
window; overlapping live contracts may not together reserve more
than the load peak. Minimum take is derived from contracted power,
term length and the take-or-pay share, and fulfilment is measured
only from confirmed deliveries, whose value is priced from the
contract rate. A delivery day may not exceed one day at contracted
power, and supply below the load minimum is flagged as evidence,
never clamped or refused: the heat was what it was.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.geoheat_loads import require_live_load
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import (
    energy_value_cents,
    ratio_bp,
    require_bp,
    require_non_negative,
    require_positive,
)

CONTRACT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
CONTRACT_TRANSITIONS = entity.DRAFT_LIFECYCLE
DELIVERY_STATUSES = ("draft", "confirmed", "locked")
DELIVERY_TRANSITIONS = entity.CONFIRMED_LOCKED_LIFECYCLE

_CONTRACT_SELECT = (
    "SELECT gh_contracts.*, gh_loads.code AS load_code,"
    " gh_loads.status AS load_status, gh_loads.kind AS load_kind,"
    " gh_loads.peak_thermal_w AS load_peak_w,"
    " gh_exchangers.code AS exchanger_code FROM gh_contracts"
    " JOIN gh_loads ON gh_loads.id = gh_contracts.load_id"
    " JOIN gh_exchangers ON gh_exchangers.id = gh_loads.exchanger_id"
)
_CONTRACT_SPEC: entity.Spec = (
    "code",
    ("load", "load_code"),
    "load_kind",
    ("exchanger", "exchanger_code"),
    "customer",
    "starts_on",
    "ends_on",
    "contracted_thermal_w",
    entity.kw_field("contracted_thermal_kw", "contracted_thermal_w"),
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "min_take_bp",
    entity.bp_field("min_take_percent", "min_take_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
contract_row = entity.row_lookup(_CONTRACT_SELECT, "gh_contracts", "heat contract")
require_live_contract = entity.status_guard(
    contract_row,
    "heat contract",
    forbidden={
        "expired": ("contract_expired", "is expired"),
        "terminated": ("contract_terminated", "is terminated"),
    },
)
require_active_contract = entity.status_guard(
    contract_row,
    "heat contract",
    forbidden={
        "expired": ("contract_expired", "is expired"),
        "terminated": ("contract_terminated", "is terminated"),
    },
    required=("active", "contract_not_active", "; this needs an active contract"),
)


def term_days(row: Row) -> int:
    return (parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))).days


def min_take_wh(row: Row) -> int:
    """Take-or-pay floor: contracted power over the term at the share."""
    return int(row["contracted_thermal_w"]) * 24 * term_days(row) * int(row["min_take_bp"]) // 10000


def present_contract(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CONTRACT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM gh_deliveries WHERE contract_id = ?"
            "   AND status = 'draft') AS draft_deliveries,"
            " (SELECT COUNT(*) FROM gh_deliveries WHERE contract_id = ?"
            "   AND status IN ('confirmed','locked')) AS confirmed_deliveries,"
            " (SELECT COALESCE(SUM(heat_wh), 0) FROM gh_deliveries"
            "   WHERE contract_id = ?"
            "   AND status IN ('confirmed','locked')) AS heat_wh,"
            " (SELECT COUNT(*) FROM gh_deliveries JOIN gh_loads"
            "   ON gh_loads.id = ? WHERE gh_deliveries.contract_id = ?"
            "   AND gh_deliveries.status IN ('confirmed','locked')"
            "   AND gh_deliveries.supply_tenths_c"
            "       < gh_loads.min_supply_tenths_c) AS below_min_days",
            (row["id"], row["id"], row["id"], row["load_id"], row["id"]),
        )
    )
    presented.update(
        entity.int_totals(
            totals, "draft_deliveries", "confirmed_deliveries", "below_min_days"
        )
    )
    heat = int(totals["heat_wh"])
    floor = min_take_wh(row)
    presented["term_days"] = term_days(row)
    presented["confirmed_heat_wh"] = heat
    presented["confirmed_value_cents"] = energy_value_cents(
        heat, int(row["price_micro_cents_per_kwh"])
    )
    presented["min_take_wh"] = floor
    presented["min_take_fulfilment_bp"] = ratio_bp(heat, floor)
    presented["min_take_shortfall_wh"] = max(floor - heat, 0)
    presented["peak_share_bp"] = ratio_bp(
        int(row["contracted_thermal_w"]), int(row["load_peak_w"])
    )
    return presented


get_contract = entity.derived_presenter(contract_row, present_contract)
list_contracts = entity.presenting_lister(
    "list_contracts",
    _CONTRACT_SELECT,
    _CONTRACT_SPEC,
    "gh_contracts.starts_on, gh_contracts.code",
    (
        ("load_code", "gh_loads.code", validate.optional_code),
        ("exchanger_code", "gh_exchangers.code", validate.optional_code),
        ("status", "gh_contracts.status", validate.choice_filter(CONTRACT_STATUSES, "status")),
        ("customer", "gh_contracts.customer", validate.name_filter("customer")),
    ),
    get_contract,
)


def add_contract(
    store: Store,
    actor: str,
    *,
    code: str,
    load_code: str,
    customer: str,
    starts_on: str,
    ends_on: str,
    contracted_thermal_w: int,
    price_micro_cents_per_kwh: int,
    min_take_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    customer = validate.require_name(customer, "customer")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise errors.ValidationError(
            f"ends_on {end} must follow starts_on {start}", code="bad_period"
        )
    require_positive(contracted_thermal_w, "contracted_thermal")
    require_positive(price_micro_cents_per_kwh, "price")
    require_bp(min_take_bp, "min_take")
    note = validate.optional_text(note, "note")
    with store.transaction():
        load = require_live_load(store, load_code)
        if contracted_thermal_w > int(load["peak_thermal_w"]):
            raise errors.ValidationError(
                f"contracted {contracted_thermal_w} W exceeds load {load_code}"
                f" peak {load['peak_thermal_w']} W",
                code="contracted_exceeds_peak",
            )
        overlapping = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(contracted_thermal_w), 0) AS w"
                " FROM gh_contracts WHERE load_id = ?"
                " AND status IN ('draft','active','suspended')"
                " AND starts_on < ? AND ? < ends_on",
                (load["id"], end.isoformat(), start.isoformat()),
            )
        )
        if int(overlapping["w"]) + contracted_thermal_w > int(load["peak_thermal_w"]):
            raise errors.ConflictError(
                f"overlapping contracts on {load_code} would reserve"
                f" {int(overlapping['w']) + contracted_thermal_w} W past its"
                f" peak {load['peak_thermal_w']} W",
                code="contract_overlap_exceeds_peak",
            )
        return entity.create_row(
            store,
            actor,
            table="gh_contracts",
            label="heat contract",
            values={
                "code": code,
                "load_id": load["id"],
                "customer": customer,
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat(),
                "contracted_thermal_w": contracted_thermal_w,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "min_take_bp": min_take_bp,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="ghcontract.add",
            entity="gh_contract",
            detail=f"{customer} on {load_code}",
            present_row=lambda s, c: get_contract(s, c),
        )


def _contract_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["load_status"] != "active":
            raise errors.ConflictError(
                f"heat contract {code} load is {row['load_status']};"
                " activation needs an active load",
                code="load_not_active",
            )
        if target == "terminated":
            draft = store.fetch_one(
                "SELECT code FROM gh_deliveries WHERE contract_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if draft is not None:
                raise errors.ConflictError(
                    f"heat contract {code} still has draft delivery {draft['code']}",
                    code="contract_drafts_live",
                )

    return guard


set_contract_status = entity.status_setter(
    CONTRACT_STATUSES,
    table="gh_contracts",
    label="heat contract",
    lookup=contract_row,
    transitions=CONTRACT_TRANSITIONS,
    audit_action="ghcontract.status",
    entity="gh_contract",
    get_one=get_contract,
    guard_factory=_contract_guard,
    expires_on=lambda row: str(row["ends_on"]),
)
