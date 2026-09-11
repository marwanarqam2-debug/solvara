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

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.entity_setters import ConfirmedDecision, confirmed_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import (
    energy_value_cents,
    ratio_bp,
    require_non_negative,
)

from solvara.geoheat_contracts_records import (
    CONTRACT_STATUSES as CONTRACT_STATUSES,
    CONTRACT_TRANSITIONS as CONTRACT_TRANSITIONS,
    DELIVERY_STATUSES as DELIVERY_STATUSES,
    DELIVERY_TRANSITIONS as DELIVERY_TRANSITIONS,
    _CONTRACT_SELECT as _CONTRACT_SELECT,
    _CONTRACT_SPEC as _CONTRACT_SPEC,
    contract_row as contract_row,
    require_live_contract as require_live_contract,
    require_active_contract as require_active_contract,
    term_days as term_days,
    min_take_wh as min_take_wh,
    present_contract as present_contract,
    get_contract as get_contract,
    list_contracts as list_contracts,
    add_contract as add_contract,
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
    presented["value_cents"] = energy_value_cents(heat, int(row["price_micro_cents_per_kwh"]))
    presented["utilisation_bp"] = ratio_bp(heat, int(row["contracted_thermal_w"]) * 24)
    presented["drop_tenths_c"] = int(row["supply_tenths_c"]) - int(row["return_tenths_c"])
    presented["meets_min_supply"] = int(row["supply_tenths_c"]) >= int(row["min_supply_tenths_c"])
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
        raise errors.ValidationError("return must be below supply", code="return_not_below_supply")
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
                f"heat {heat_wh} Wh exceeds one day at contracted power" f" ({cap} Wh)",
                code="delivery_exceeds_contracted",
            )
        existing = store.fetch_one(
            "SELECT code FROM gh_deliveries WHERE contract_id = ? AND period_on = ?",
            (contract["id"], day.isoformat()),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"contract {contract_code} already has delivery" f" {existing['code']} on {day}",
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


_DELIVERY_DECISION = ConfirmedDecision(
    audit_action="ghdelivery.status",
    entity="gh_delivery",
    label="heat delivery",
    period_column="period_on",
    period_label="period_on",
    table="gh_deliveries",
    transitions=DELIVERY_TRANSITIONS,
)


set_delivery_status = confirmed_status_setter(
    DELIVERY_STATUSES, lookup=delivery_row, present_row=get_delivery, decision=_DELIVERY_DECISION
)
