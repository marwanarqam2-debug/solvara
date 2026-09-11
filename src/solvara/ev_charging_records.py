"""Charging sessions.

Split from ``ev_charging`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ev_charging``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.entity_lifecycle import (
    transition_binder,
)
from solvara.ev_admission import (
    energy_value_milli_cents,
)

__all__ = ["energy_value_milli_cents"]
from solvara.store import Row
from solvara.timeutil import parse_instant
from solvara.units import (
    format_cents,
    half_up_div,
)
from solvara.validate import choice_filter, optional_code

SESSION_STATUSES = ("active", "completed", "interrupted", "cancelled")
# State-of-charge movement may lag net energy by charging losses and
# gauge rounding; a fifth of the pack is the plausibility allowance.
SOC_TOLERANCE_BP = 2_000

_SESSION_SELECT = (
    "SELECT charging_sessions.*, ev_chargers.code AS charger_code,"
    " ev_chargers.site_id AS charger_site_id, sites.code AS site_code,"
    " ev_vehicles.code AS vehicle_code, ev_vehicles.fleet_name AS fleet_name,"
    " ev_connectors.code AS connector_code, ev_hubs.code AS hub_code"
    " FROM charging_sessions"
    " JOIN ev_chargers ON ev_chargers.id = charging_sessions.charger_id"
    " JOIN sites ON sites.id = ev_chargers.site_id"
    " JOIN ev_vehicles ON ev_vehicles.id = charging_sessions.vehicle_id"
    " LEFT JOIN ev_connectors ON ev_connectors.id = charging_sessions.connector_id"
    " LEFT JOIN ev_hubs ON ev_hubs.id = ev_chargers.hub_id"
)


def _duration_seconds(row: Row) -> int | None:
    if not row["ends_at"]:
        return None
    start = parse_instant(str(row["starts_at"]), "starts_at")
    end = parse_instant(str(row["ends_at"]), "ends_at")
    return int((end - start).total_seconds())


def _cost_cents(row: Row) -> int:
    return half_up_div(int(row["cost_milli_cents"]), 1_000)


_SESSION_SPEC: entity.Spec = (
    "code",
    ("charger", "charger_code"),
    ("connector", "connector_code"),
    ("hub", "hub_code"),
    ("vehicle", "vehicle_code"),
    ("site", "site_code"),
    "fleet_name",
    "starts_at",
    "ends_at",
    ("duration_seconds", _duration_seconds),
    "energy_delivered_wh",
    entity.kwh_field("energy_delivered_kwh", "energy_delivered_wh"),
    "energy_exported_wh",
    entity.kwh_field("energy_exported_kwh", "energy_exported_wh"),
    ("net_energy_wh", lambda row: int(row["energy_delivered_wh"]) - int(row["energy_exported_wh"])),
    "tariff_reference",
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "export_price_micro_cents_per_kwh",
    entity.price_field("export_price_usd_per_kwh", "export_price_micro_cents_per_kwh"),
    "session_fee_cents",
    entity.cents_field("session_fee_usd", "session_fee_cents"),
    "cost_milli_cents",
    ("cost_cents", _cost_cents),
    ("cost_usd", lambda row: format_cents(_cost_cents(row))),
    "soc_start_bp",
    entity.bp_field("soc_start_percent", "soc_start_bp"),
    "soc_end_bp",
    entity.bp_field("soc_end_percent", "soc_end_bp", optional=True),
    (
        "soc_gain_bp",
        lambda row: (
            int(row["soc_end_bp"]) - int(row["soc_start_bp"])
            if row["soc_end_bp"] is not None
            else None
        ),
    ),
    "status",
    "created_by",
    "closed_by",
    *entity.SPEC_TAIL,
)
session_row = entity.row_lookup(_SESSION_SELECT, "charging_sessions", "charging session")
get_session = entity.presenter(session_row, _SESSION_SPEC)
list_sessions = entity.lister(
    "list_sessions",
    _SESSION_SELECT,
    _SESSION_SPEC,
    "charging_sessions.starts_at, charging_sessions.code",
    (
        ("charger_code", "ev_chargers.code", optional_code),
        ("connector_code", "ev_connectors.code", optional_code),
        ("hub_code", "ev_hubs.code", optional_code),
        ("vehicle_code", "ev_vehicles.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("status", "charging_sessions.status", choice_filter(SESSION_STATUSES, "status")),
    ),
)


_session_move = transition_binder(
    session_row,
    spec=_SESSION_SPEC,
    table="charging_sessions",
    label="charging session",
    entity="charging_session",
)
