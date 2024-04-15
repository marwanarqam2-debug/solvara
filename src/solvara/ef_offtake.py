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

from __future__ import annotations

from collections.abc import Callable

from solvara import ef_plants, entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, require_bp, require_non_negative, require_positive
from solvara.validity import require_window

TERMINAL_MODES = ("marine", "rail", "road", "pipeline")
TERMINAL_STATUSES = ("draft", "active", "suspended", "retired")
TERMINAL_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
CONTRACT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
CONTRACT_TRANSITIONS = entity.DRAFT_LIFECYCLE
# Shipment states that promise tonnes against a contract.
PROMISED_SHIPMENT_STATUSES = ("planned", "loading", "loaded", "in_transit", "delivered")

_TERMINAL_SELECT = (
    "SELECT ef_terminals.*, sites.code AS site_code FROM ef_terminals"
    " JOIN sites ON sites.id = ef_terminals.site_id"
)
_TERMINAL_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "mode",
    "berths",
    "max_loading_tonnes_per_day",
    "status",
    "opened_on",
    "created_by",
    *entity.SPEC_TAIL,
)
terminal_row = entity.row_lookup(_TERMINAL_SELECT, "ef_terminals", "loading terminal")

require_active_terminal = entity.status_guard(
    terminal_row,
    "loading terminal",
    forbidden={"retired": ("terminal_retired", "is retired")},
    required=("active", "terminal_not_active", "; loading needs an active terminal"),
)

_CONTRACT_SELECT = (
    "SELECT ef_contracts.*, ef_plants.code AS plant_code,"
    " ef_plants.product AS product, sites.code AS site_code"
    " FROM ef_contracts"
    " JOIN ef_plants ON ef_plants.id = ef_contracts.plant_id"
    " JOIN sites ON sites.id = ef_plants.site_id"
)
_CONTRACT_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "product",
    "buyer",
    "starts_on",
    "ends_on",
    "total_tonnes",
    "price_cents_per_tonne",
    entity.cents_field("price_per_tonne_usd", "price_cents_per_tonne"),
    "take_or_pay_bp",
    entity.bp_field("take_or_pay_percent", "take_or_pay_bp"),
    "max_carbon_tenths_g_per_mj",
    entity.tenths_field("max_carbon_g_per_mj", "max_carbon_tenths_g_per_mj"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
contract_row = entity.row_lookup(_CONTRACT_SELECT, "ef_contracts", "offtake contract")


def present_terminal(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _TERMINAL_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ef_shipments WHERE terminal_id = ?"
            "   AND status IN ('planned','loading','loaded','in_transit'))"
            "   AS open_shipments,"
            " (SELECT COALESCE(SUM(quantity_tonnes), 0) FROM ef_shipments"
            "   WHERE terminal_id = ? AND status IN"
            "   ('loaded','in_transit','delivered')) AS loaded_tonnes,"
            " (SELECT COUNT(*) FROM ef_shipments WHERE terminal_id = ?"
            "   AND status = 'delivered') AS delivered_shipments",
            (row["id"],) * 3,
        )
    )
    presented.update(
        entity.int_totals(totals, "open_shipments", "loaded_tonnes", "delivered_shipments")
    )
    return presented


get_terminal = entity.derived_presenter(terminal_row, present_terminal)
list_terminals = entity.presenting_lister(
    "list_terminals",
    _TERMINAL_SELECT,
    _TERMINAL_SPEC,
    "ef_terminals.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "ef_terminals.status",
            validate.choice_filter(TERMINAL_STATUSES, "status"),
        ),
        ("mode", "ef_terminals.mode", validate.choice_filter(TERMINAL_MODES, "mode")),
    ),
    get_terminal,
)


def add_terminal(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    mode: str,
    berths: int,
    max_loading_tonnes_per_day: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    mode = validate.require_choice(mode, TERMINAL_MODES, "mode")
    require_positive(berths, "berths")
    require_positive(max_loading_tonnes_per_day, "max_loading_tonnes_per_day")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ef_terminals",
            label="loading terminal",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "mode": mode,
                "berths": berths,
                "max_loading_tonnes_per_day": max_loading_tonnes_per_day,
                "status": "draft",
                "opened_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="efterminal.add",
            entity="ef_terminal",
            detail=f"{mode} terminal {name} at {site_code}",
            present_row=lambda s, c: get_terminal(s, c),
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


def set_terminal_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (stamps opened_on) / suspended / retired."""
    target = validate.require_choice(status, TERMINAL_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = terminal_row(store, code)
        entity.check_transition(
            "loading terminal", code, str(row["status"]), target, TERMINAL_TRANSITIONS
        )
        _terminal_status_guard(store, code, target)(row)
        extra: dict[str, object] = {}
        if target == "active" and row["opened_on"] is None:
            extra = {"opened_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ef_terminals",
            label="loading terminal",
            row=row,
            target=target,
            transitions=TERMINAL_TRANSITIONS,
            audit_action="efterminal.status",
            entity="ef_terminal",
            extra=extra,
        )
        return get_terminal(store, code)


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
