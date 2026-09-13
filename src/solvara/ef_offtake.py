"""Loading terminals and offtake contracts.

A terminal is where product leaves: marine berths, rail, road or
pipeline, with a daily loading cap shipments are planned against.
It registers draft, opens active, and may suspend and retire;
retirement is refused while a shipment is still open there.

An offtake contract commits one plant's product to one buyer over
a window: total tonnes, price per tonne, a take-or-pay share and
the carbon-intensity cap deliveries must respect — never looser
than the plant's own limit. Activation refuses an overlapping
live contract for the same plant and buyer, so the same tonnes
are never sold twice. Presentation derives delivered, promised
and remaining tonnes and the take-or-pay shortfall from shipment
states, the same figures shipment planning enforces.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import ef_plants, entity, errors, validate
from solvara.entity_setters import OpenedDecision, opened_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, require_bp, require_non_negative, require_positive
from solvara.validity import require_window

from solvara.ef_offtake_records import (
    TERMINAL_MODES as TERMINAL_MODES,
    TERMINAL_STATUSES as TERMINAL_STATUSES,
    TERMINAL_TRANSITIONS as TERMINAL_TRANSITIONS,
    CONTRACT_STATUSES as CONTRACT_STATUSES,
    CONTRACT_TRANSITIONS as CONTRACT_TRANSITIONS,
    PROMISED_SHIPMENT_STATUSES as PROMISED_SHIPMENT_STATUSES,
    _TERMINAL_SELECT as _TERMINAL_SELECT,
    _TERMINAL_SPEC as _TERMINAL_SPEC,
    terminal_row as terminal_row,
    require_active_terminal as require_active_terminal,
    _CONTRACT_SELECT as _CONTRACT_SELECT,
    _CONTRACT_SPEC as _CONTRACT_SPEC,
    contract_row as contract_row,
    present_terminal as present_terminal,
    get_terminal as get_terminal,
    list_terminals as list_terminals,
    add_terminal as add_terminal,
)


def _terminal_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target != "retired":
            return
        found = store.fetch_one(
            "SELECT code FROM ef_shipments WHERE terminal_id = ?"
            " AND status IN ('planned','loading','loaded','in_transit')"
            " ORDER BY code LIMIT 1",
            (row["id"],),
        )
        if found is not None:
            raise errors.ConflictError(
                f"loading terminal {code} still has open shipment" f" {found['code']}",
                code="terminal_shipments_open",
            )

    return guard


_TERMINAL_DECISION = OpenedDecision(
    audit_action="efterminal.status",
    entity="ef_terminal",
    label="loading terminal",
    table="ef_terminals",
    transitions=TERMINAL_TRANSITIONS,
)


set_terminal_status = opened_status_setter(
    TERMINAL_STATUSES,
    lookup=terminal_row,
    get_one=get_terminal,
    decision=_TERMINAL_DECISION,
    guard_factory=_terminal_status_guard,
)


def contract_tonnes(store: Store, contract_id: int) -> tuple[int, int]:
    """(promised, delivered) tonnes over a contract's shipments."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(CASE WHEN status IN"
            "   ('planned','loading','loaded','in_transit','delivered')"
            "   THEN quantity_tonnes ELSE 0 END), 0) AS promised,"
            " COALESCE(SUM(CASE WHEN status = 'delivered'"
            "   THEN quantity_tonnes ELSE 0 END), 0) AS delivered"
            " FROM ef_shipments WHERE contract_id = ?",
            (contract_id,),
        )
    )
    return int(row["promised"]), int(row["delivered"])


def present_contract(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CONTRACT_SPEC)
    promised, delivered = contract_tonnes(store, int(row["id"]))
    total = int(row["total_tonnes"])
    take_or_pay_min = half_up_div(total * int(row["take_or_pay_bp"]), 10_000)
    presented["promised_tonnes"] = promised
    presented["delivered_tonnes"] = delivered
    presented["remaining_tonnes"] = total - promised
    presented["take_or_pay_min_tonnes"] = take_or_pay_min
    presented["take_or_pay_shortfall_tonnes"] = max(0, take_or_pay_min - delivered)
    presented["contract_value_cents"] = total * int(row["price_cents_per_tonne"])
    presented["delivered_value_cents"] = delivered * int(row["price_cents_per_tonne"])
    return presented


get_contract = entity.derived_presenter(contract_row, present_contract)
list_contracts = entity.presenting_lister(
    "list_contracts",
    _CONTRACT_SELECT,
    _CONTRACT_SPEC,
    "ef_contracts.starts_on, ef_contracts.code",
    (
        ("plant_code", "ef_plants.code", validate.optional_code),
        ("buyer", "ef_contracts.buyer", validate.name_filter("buyer")),
        (
            "status",
            "ef_contracts.status",
            validate.choice_filter(CONTRACT_STATUSES, "status"),
        ),
    ),
    get_contract,
)


def add_contract(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    buyer: str,
    starts_on: str,
    ends_on: str,
    total_tonnes: int,
    price_cents_per_tonne: int,
    take_or_pay_bp: int,
    max_carbon_tenths_g_per_mj: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    buyer = validate.require_name(buyer, "buyer")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    require_window(starts, ends, "offtake contract")
    require_positive(total_tonnes, "total_tonnes")
    require_non_negative(price_cents_per_tonne, "price_per_tonne")
    require_bp(take_or_pay_bp, "take_or_pay")
    require_positive(max_carbon_tenths_g_per_mj, "max_carbon_g_per_mj")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = ef_plants.plant_row(store, plant_code)
        if plant["status"] == "retired":
            raise errors.ConflictError(
                f"e-fuel plant {plant_code} is retired", code="plant_retired"
            )
        if max_carbon_tenths_g_per_mj > int(plant["carbon_limit_tenths_g_per_mj"]):
            raise errors.ValidationError(
                f"contract carbon cap {max_carbon_tenths_g_per_mj} tenths"
                f" g/MJ is looser than plant {plant_code} limit"
                f" {plant['carbon_limit_tenths_g_per_mj']}",
                code="carbon_cap_over_plant_limit",
            )
        return entity.create_row(
            store,
            actor,
            table="ef_contracts",
            label="offtake contract",
            values={
                "code": code,
                "plant_id": plant["id"],
                "buyer": buyer,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "total_tonnes": total_tonnes,
                "price_cents_per_tonne": price_cents_per_tonne,
                "take_or_pay_bp": take_or_pay_bp,
                "max_carbon_tenths_g_per_mj": max_carbon_tenths_g_per_mj,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="efcontract.add",
            entity="ef_contract",
            detail=f"{total_tonnes} t for {buyer} from {plant_code}",
            present_row=lambda s, c: get_contract(s, c),
        )


def _contract_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            clash = entity.overlapping_code(
                store,
                "ef_contracts",
                equals={"plant_id": row["plant_id"], "buyer": row["buyer"]},
                statuses=("active", "suspended"),
                row=row,
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"offtake contract {code} overlaps live contract {clash}"
                    f" for {row['buyer']}",
                    code="contract_overlap",
                )
        if target in ("expired", "terminated"):
            found = store.fetch_one(
                "SELECT code FROM ef_shipments WHERE contract_id = ?"
                " AND status IN ('planned','loading','loaded','in_transit')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"offtake contract {code} still has open shipment" f" {found['code']}",
                    code="contract_shipments_open",
                )

    return guard


set_contract_status = entity.status_setter(
    CONTRACT_STATUSES,
    table="ef_contracts",
    label="offtake contract",
    lookup=contract_row,
    transitions=CONTRACT_TRANSITIONS,
    audit_action="efcontract.status",
    entity="ef_contract",
    get_one=get_contract,
    guard_factory=_contract_status_guard,
    expires_on="ends_on",
)
