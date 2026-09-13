"""Loading terminals and offtake contracts.

Split from ``ef_offtake`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ef_offtake``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, sites, validate
from solvara.entity_lifecycle import (
    DRAFT_ACTIVE_LIFECYCLE,
    DRAFT_LIFECYCLE,
    DRAFT_STATUSES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_positive

TERMINAL_MODES = ("marine", "rail", "road", "pipeline")
TERMINAL_STATUSES = entity.DRAFT_ACTIVE_STATUSES
TERMINAL_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
CONTRACT_STATUSES = DRAFT_STATUSES
CONTRACT_TRANSITIONS = DRAFT_LIFECYCLE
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
