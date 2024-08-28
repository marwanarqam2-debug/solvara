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


_DELIVERY_SELECT = (
    "SELECT gh_deliveries.*, gh_contracts.code AS contract_code,"
    " gh_contracts.customer AS customer,"
    " gh_contracts.contracted_thermal_w AS contracted_thermal_w,"
    " gh_contracts.price_micro_cents_per_kwh AS price_micro_cents_per_kwh,"
    " gh_loads.code AS load_code, gh_loads.kind AS load_kind,"
    " gh_loads.min_supply_tenths_c AS min_supply_tenths_c"
    " FROM gh_deliveries"
    " JOIN gh_contracts ON gh_contracts.id = gh_deliveries.contract_id"
    " JOIN gh_loads ON gh_loads.id = gh_contracts.load_id"
)
_DELIVERY_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    ("load", "load_code"),
    "load_kind",
    "customer",
    "period_on",
    "heat_wh",
    entity.kwh_field("heat_kwh", "heat_wh"),
    "supply_tenths_c",
    entity.tenths_field("supply_c", "supply_tenths_c"),
    "return_tenths_c",
    entity.tenths_field("return_c", "return_tenths_c"),
    "flow_milli_kg_s",
    entity.milli_field("flow_kg_s", "flow_milli_kg_s"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
delivery_row = entity.row_lookup(_DELIVERY_SELECT, "gh_deliveries", "heat delivery")


def present_delivery(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DELIVERY_SPEC)
    heat = int(row["heat_wh"])
    presented["value_cents"] = energy_value_cents(
        heat, int(row["price_micro_cents_per_kwh"])
    )
    presented["utilisation_bp"] = ratio_bp(heat, int(row["contracted_thermal_w"]) * 24)
    presented["drop_tenths_c"] = int(row["supply_tenths_c"]) - int(row["return_tenths_c"])
    presented["meets_min_supply"] = int(row["supply_tenths_c"]) >= int(
        row["min_supply_tenths_c"]
    )
    # Heat implied by flow and drop over a day, for cross-checking the
    # metered figure; presented as evidence, never substituted for it.
    presented["flow_implied_wh"] = (
        int(row["flow_milli_kg_s"])
        * 4186
        * (int(row["supply_tenths_c"]) - int(row["return_tenths_c"]))
        * 24
        // 10_000
    )
    return presented


get_delivery = entity.derived_presenter(delivery_row, present_delivery)
list_deliveries = entity.presenting_lister(
    "list_deliveries",
    _DELIVERY_SELECT,
    _DELIVERY_SPEC,
    "gh_deliveries.period_on, gh_deliveries.code",
    (
        ("contract_code", "gh_contracts.code", validate.optional_code),
        ("load_code", "gh_loads.code", validate.optional_code),
        ("status", "gh_deliveries.status", validate.choice_filter(DELIVERY_STATUSES, "status")),
    ),
    get_delivery,
)


def add_delivery(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    period_on: str,
    heat_wh: int,
    supply_tenths_c: int,
    return_tenths_c: int,
    flow_milli_kg_s: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(period_on, "period_on")
    require_non_negative(heat_wh, "heat")
    for value, field in ((supply_tenths_c, "supply"), (return_tenths_c, "return")):
        if not 0 <= value <= 2500:
            raise errors.ValidationError(
                f"{field} must be between 0 and 250.0 C",
                code="temperature_out_of_range",
            )
    if return_tenths_c >= supply_tenths_c:
        raise errors.ValidationError(
            "return must be below supply", code="return_not_below_supply"
        )
    require_non_negative(flow_milli_kg_s, "flow")
    if heat_wh > 0 and flow_milli_kg_s == 0:
        raise errors.ValidationError(
            "delivered heat needs a measured flow", code="heat_without_flow"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = require_active_contract(store, contract_code)
        if not str(contract["starts_on"]) <= day.isoformat() < str(contract["ends_on"]):
            raise errors.ValidationError(
                f"period_on {day} is outside contract {contract_code} window"
                f" {contract['starts_on']}..{contract['ends_on']}",
                code="delivery_outside_contract",
            )
        cap = int(contract["contracted_thermal_w"]) * 24
        if heat_wh > cap:
            raise errors.ValidationError(
                f"heat {heat_wh} Wh exceeds one day at contracted power"
                f" ({cap} Wh)",
                code="delivery_exceeds_contracted",
            )
        existing = store.fetch_one(
            "SELECT code FROM gh_deliveries WHERE contract_id = ? AND period_on = ?",
            (contract["id"], day.isoformat()),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"contract {contract_code} already has delivery"
                f" {existing['code']} on {day}",
                code="delivery_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="gh_deliveries",
            label="heat delivery",
            values={
                "code": code,
                "contract_id": contract["id"],
                "period_on": day.isoformat(),
                "heat_wh": heat_wh,
                "supply_tenths_c": supply_tenths_c,
                "return_tenths_c": return_tenths_c,
                "flow_milli_kg_s": flow_milli_kg_s,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="ghdelivery.add",
            entity="gh_delivery",
            detail=f"{heat_wh} Wh on {contract_code} at {day}",
            present_row=lambda s, c: get_delivery(s, c),
        )


def set_delivery_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, DELIVERY_STATUSES, "status")
    return entity.confirmed_lifecycle(
        store,
        actor,
        lookup=delivery_row,
        code=code,
        target=target,
        transitions=DELIVERY_TRANSITIONS,
        table="gh_deliveries",
        label="heat delivery",
        entity="gh_delivery",
        audit_action="ghdelivery.status",
        present_row=get_delivery,
        period_column="period_on",
        period_label="period_on",
        on=on,
    )
