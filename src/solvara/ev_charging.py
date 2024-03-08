"""Charging sessions.

A session starts on an available charger with an active vehicle, a
starting state of charge and a price: either an import tariff valid
at the charger site when the session starts (snapshotted, so later
tariff edits never rewrite history) or an explicit price. Closing a
session records delivered and exported energy and the ending state
of charge; export is refused unless both charger and vehicle are
bidirectional, energy is capped by the weaker of the charger and
vehicle power ratings over the elapsed window, and the state-of-
charge movement must broadly agree with the net energy, allowing
charging losses. Cost is exact integer milli-cents: delivered energy
at the charge price minus exported energy at the export price, plus
any session fee snapshotted from an EV tariff.

A session may name its connector (rating-capped, inlet-matched), an
EV tariff (energy/export prices and session fee snapshotted, with
time-of-use bands resolved at start) and a reservation (checked in
as the session starts, inside its booked window). On a hub charger
the committed load of active sessions may not breach the hub grid
connection or an approved load cap covering the start.

"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.ev_connectors import connector_row
from solvara.ev_fleet import charger_row, live_blocker, vehicle_row
from solvara.ev_hubs import hub_row, require_hub_headroom
from solvara.ev_reservations import reservation_row
from solvara.ev_tariffs import resolve_tariff
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import (
    format_cents,
    half_up_div,
    require_bp,
    require_non_negative,
)
from solvara.validate import choice_filter, optional_code, optional_text, require_code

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


_session_move = entity.transition_binder(
    session_row,
    spec=_SESSION_SPEC,
    table="charging_sessions",
    label="charging session",
    entity="charging_session",
)


def energy_value_milli_cents(wh: int, micro_cents_per_kwh: int) -> int:
    """Exact milli-cents for ``wh`` at a micro-cent price, half-up."""
    return half_up_div(wh * micro_cents_per_kwh, 1_000_000)


def _resolve_price(
    store: Store,
    charger: Row,
    starts_stamp: str,
    tariff_code: str | None,
    price_micro: int | None,
) -> tuple[int | None, str, int]:
    """Tariff snapshot or explicit price; exactly one source."""
    if tariff_code and price_micro is not None:
        raise ValidationError(
            "give either a tariff reference or an explicit price, not both",
            code="price_ambiguous",
        )
    if tariff_code:
        tariff = store.fetch_one(
            "SELECT tariffs.*, sites.code AS site_code FROM tariffs"
            " JOIN sites ON sites.id = tariffs.site_id WHERE tariffs.code = ?",
            (require_code(tariff_code, "tariff"),),
        )
        if tariff is None:
            raise ValidationError(f"tariff {tariff_code} not found", code="tariff_not_found")
        if tariff["kind"] != "import":
            raise ValidationError(
                f"tariff {tariff_code} is an {tariff['kind']} tariff; charging buys import",
                code="tariff_wrong_kind",
            )
        if int(tariff["site_id"]) != int(charger["site_id"]):
            raise ValidationError(
                f"tariff {tariff_code} belongs to {tariff['site_code']},"
                f" not the charger site {charger['site_code']}",
                code="tariff_wrong_site",
            )
        if starts_stamp < str(tariff["valid_from"]) or (
            tariff["valid_to"] and starts_stamp >= str(tariff["valid_to"])
        ):
            raise ValidationError(
                f"tariff {tariff_code} is not valid at {starts_stamp}",
                code="tariff_not_valid",
            )
        return int(tariff["id"]), tariff_code, int(tariff["price_micro_cents_per_kwh"])
    if price_micro is None:
        raise ValidationError(
            "a charging price is required (--tariff or --price-usd-per-kwh)",
            code="price_required",
        )
    require_non_negative(price_micro, "price")
    return None, "", price_micro


def _require_pair_ready(store: Store, charger: Row, vehicle: Row) -> None:
    if charger["status"] != "available":
        raise ConflictError(
            f"ev charger {charger['code']} is {charger['status']};"
            " only available chargers start sessions",
            code="charger_not_available",
        )
    if vehicle["status"] != "active":
        raise ConflictError(
            f"ev vehicle {vehicle['code']} is {vehicle['status']};" " only active vehicles charge",
            code="vehicle_not_active",
        )
    for column, row, label in (
        ("charger_id", charger, "ev charger"),
        ("vehicle_id", vehicle, "ev vehicle"),
    ):
        blocker = live_blocker(store, column, row["id"])
        if blocker is not None:
            raise ConflictError(
                f"{label} {row['code']} already has live commitment {blocker}",
                code="already_committed",
            )


def _resolve_connector(
    store: Store,
    charger: Row,
    vehicle: Row,
    connector_code: str | None,
    reservation: Row | None,
) -> Row | None:
    """Connector for the session: named, or the reservation's."""
    if reservation is not None:
        booked = str(reservation["connector_code"])
        if connector_code is not None and connector_code != booked:
            raise ValidationError(
                f"reservation {reservation['code']} books connector {booked},"
                f" not {connector_code}",
                code="reservation_connector_mismatch",
            )
        connector_code = booked
    if connector_code is None:
        return None
    connector = connector_row(store, connector_code)
    if int(connector["charger_id"]) != int(charger["id"]):
        raise ValidationError(
            f"ev connector {connector_code} is on charger"
            f" {connector['charger_code']}, not {charger['code']}",
            code="connector_wrong_charger",
        )
    if connector["status"] != "available":
        raise ConflictError(
            f"ev connector {connector_code} is {connector['status']};"
            " only available connectors start sessions",
            code="connector_not_available",
        )
    inlet = vehicle["connector_type"]
    if inlet and inlet != connector["connector_type"]:
        raise ValidationError(
            f"ev vehicle {vehicle['code']} inlet is {inlet},"
            f" connector {connector_code} is {connector['connector_type']}",
            code="connector_type_mismatch",
        )
    live = store.fetch_one(
        "SELECT code FROM charging_sessions WHERE connector_id = ?"
        " AND status = 'active' ORDER BY code LIMIT 1",
        (connector["id"],),
    )
    if live is not None:
        raise ConflictError(
            f"ev connector {connector_code} already has live session {live['code']}",
            code="already_committed",
        )
    return connector


def _resolve_reservation(
    store: Store,
    vehicle: Row,
    reservation_code: str | None,
    starts: str,
) -> Row | None:
    if reservation_code is None:
        return None
    reservation = reservation_row(store, reservation_code)
    if reservation["status"] not in ("reserved", "checked_in"):
        raise ConflictError(
            f"ev reservation {reservation_code} is {reservation['status']}",
            code="reservation_not_live",
        )
    if int(reservation["vehicle_id"]) != int(vehicle["id"]):
        raise ValidationError(
            f"ev reservation {reservation_code} is for vehicle"
            f" {reservation['vehicle_code']}, not {vehicle['code']}",
            code="reservation_vehicle_mismatch",
        )
    if not str(reservation["starts_at"]) <= starts < str(reservation["ends_at"]):
        raise ValidationError(
            f"session start {starts} is outside reservation"
            f" {reservation_code} window"
            f" {reservation['starts_at']}..{reservation['ends_at']}",
            code="outside_reservation_window",
        )
    return reservation


def start_session(
    store: Store,
    actor: str,
    *,
    code: str,
    charger_code: str,
    vehicle_code: str,
    starts_at: str,
    soc_start_bp: int,
    tariff_code: str | None = None,
    ev_tariff_code: str | None = None,
    price_micro_cents_per_kwh: int | None = None,
    export_price_micro_cents_per_kwh: int | None = None,
    connector_code: str | None = None,
    reservation_code: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    require_bp(soc_start_bp, "soc_start")
    starts = format_instant(parse_instant(starts_at, "starts_at"))
    if export_price_micro_cents_per_kwh is not None:
        require_non_negative(export_price_micro_cents_per_kwh, "export_price")
    sources = [bool(tariff_code), bool(ev_tariff_code), price_micro_cents_per_kwh is not None]
    if sum(sources) > 1:
        raise ValidationError(
            "give one price source: --tariff, --ev-tariff or --price-usd-per-kwh",
            code="price_ambiguous",
        )
    with store.transaction():
        charger = charger_row(store, charger_code)
        vehicle = vehicle_row(store, vehicle_code)
        _require_pair_ready(store, charger, vehicle)
        clash = store.fetch_one(
            "SELECT code FROM charging_sessions WHERE ends_at IS NOT NULL"
            " AND starts_at <= ? AND ? < ends_at"
            " AND (charger_id = ? OR vehicle_id = ?) ORDER BY code LIMIT 1",
            (starts, starts, charger["id"], vehicle["id"]),
        )
        if clash is not None:
            raise ConflictError(
                f"start {starts} falls inside recorded session {clash['code']}",
                code="session_overlap",
            )
        reservation = _resolve_reservation(store, vehicle, reservation_code, starts)
        connector = _resolve_connector(store, charger, vehicle, connector_code, reservation)
        if charger["hub_id"] is not None:
            hub = hub_row(store, str(charger["hub_code"]))
            committed = min(
                int(charger["max_power_w"]),
                int(connector["max_power_w"]) if connector else int(charger["max_power_w"]),
                int(vehicle["max_charge_w"]),
            )
            require_hub_headroom(store, hub, at_stamp=starts, additional_w=committed)
        session_fee = 0
        tariff_export: int | None = None
        if ev_tariff_code:
            price, tariff_export, session_fee = resolve_tariff(
                store,
                tariff_code=ev_tariff_code,
                site_id=charger["site_id"],
                site_code=str(charger["site_code"]),
                starts_stamp=starts,
            )
            tariff_id, reference = None, ev_tariff_code
        else:
            tariff_id, reference, price = _resolve_price(
                store, charger, starts, tariff_code, price_micro_cents_per_kwh
            )
        export_price = (
            export_price_micro_cents_per_kwh
            if export_price_micro_cents_per_kwh is not None
            else tariff_export
            if tariff_export is not None
            else price
        )
        created = entity.create_row(
            store,
            actor,
            table="charging_sessions",
            label="charging session",
            values={
                "code": code,
                "charger_id": charger["id"],
                "vehicle_id": vehicle["id"],
                "connector_id": connector["id"] if connector else None,
                "starts_at": starts,
                "tariff_id": tariff_id,
                "tariff_reference": reference,
                "price_micro_cents_per_kwh": price,
                "export_price_micro_cents_per_kwh": export_price,
                "session_fee_cents": session_fee,
                "soc_start_bp": soc_start_bp,
                "status": "active",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="charge.start",
            entity="charging_session",
            detail=f"{vehicle_code} on {charger_code} at {starts}",
            present_row=lambda s, c: get_session(s, c),
        )
        if reservation is not None and reservation["status"] == "reserved":
            entity.update_row(store, "ev_reservations", reservation["id"], {"status": "checked_in"})
            store.audit(
                actor,
                "evreservation.status",
                "ev_reservation",
                str(reservation["code"]),
                f"checked in by session {code}",
            )
        return created


def _check_energy_window(
    *,
    label: str,
    wh: int,
    limit_w: int,
    seconds: int,
) -> None:
    """Energy over a window cannot beat the weaker power rating."""
    if wh * 3_600 > limit_w * seconds:
        raise ValidationError(
            f"{label} {wh} Wh exceeds {limit_w} W over {seconds} seconds",
            code="energy_above_power_limit",
        )


def _close_session(
    store: Store,
    actor: str,
    code: str,
    *,
    target: str,
    ends_at: str,
    delivered_wh: int,
    exported_wh: int,
    soc_end_bp: int,
) -> Payload:
    require_bp(soc_end_bp, "soc_end")
    require_non_negative(delivered_wh, "energy_delivered")
    require_non_negative(exported_wh, "energy_exported")
    ends = parse_instant(ends_at, "ends_at")
    with store.transaction():
        row = session_row(store, code)
        if row["status"] != "active":
            raise ConflictError(
                f"charging session {code} is already {row['status']}",
                code="already_in_status" if row["status"] == target else "bad_transition",
            )
        charger = charger_row(store, str(row["charger_code"]))
        vehicle = vehicle_row(store, str(row["vehicle_code"]))
        connector = (
            connector_row(store, str(row["connector_code"])) if row["connector_id"] else None
        )
        connector_w = int(connector["max_power_w"]) if connector else int(charger["max_power_w"])
        starts = parse_instant(str(row["starts_at"]), "starts_at")
        if ends <= starts:
            raise ValidationError(
                f"ends_at {format_instant(ends)} must be after starts_at {row['starts_at']}",
                code="bad_period",
            )
        seconds = int((ends - starts).total_seconds())
        if target == "completed" and delivered_wh + exported_wh == 0:
            raise ValidationError(
                "a completed session moved no energy; interrupt or cancel it instead",
                code="session_no_energy",
            )
        if exported_wh > 0 and connector is not None and not connector["bidirectional"]:
            raise ConflictError(
                f"ev connector {connector['code']} is not bidirectional;"
                " exported energy needs a bidirectional connector",
                code="export_not_bidirectional",
            )
        if exported_wh > 0 and not (charger["bidirectional"] and vehicle["v2g_capable"]):
            raise ConflictError(
                "export needs a bidirectional charger and a v2g-capable vehicle;"
                f" {charger['code']} bidirectional={bool(charger['bidirectional'])},"
                f" {vehicle['code']} v2g={bool(vehicle['v2g_capable'])}",
                code="export_not_bidirectional",
            )
        _check_energy_window(
            label="delivered energy",
            wh=delivered_wh,
            limit_w=min(int(charger["max_power_w"]), connector_w, int(vehicle["max_charge_w"])),
            seconds=seconds,
        )
        _check_energy_window(
            label="exported energy",
            wh=exported_wh,
            limit_w=min(int(charger["max_power_w"]), connector_w, int(vehicle["max_discharge_w"])),
            seconds=seconds,
        )
        net_wh = delivered_wh - exported_wh
        soc_start = int(row["soc_start_bp"])
        if net_wh > 0 and soc_end_bp < soc_start:
            raise ValidationError(
                "state of charge fell while the session net-charged the vehicle",
                code="soc_direction",
            )
        if net_wh < 0 and soc_end_bp > soc_start:
            raise ValidationError(
                "state of charge rose while the session net-exported from the vehicle",
                code="soc_direction",
            )
        capacity = int(vehicle["battery_capacity_wh"])
        implied_wh = half_up_div(capacity * (soc_end_bp - soc_start), 10_000)
        tolerance_wh = capacity * SOC_TOLERANCE_BP // 10_000
        if abs(net_wh - implied_wh) > tolerance_wh:
            raise ValidationError(
                f"net energy {net_wh} Wh disagrees with state-of-charge movement"
                f" implying {implied_wh} Wh of a {capacity} Wh pack",
                code="soc_energy_mismatch",
            )
        cost = (
            energy_value_milli_cents(delivered_wh, int(row["price_micro_cents_per_kwh"]))
            - energy_value_milli_cents(exported_wh, int(row["export_price_micro_cents_per_kwh"]))
            + int(row["session_fee_cents"]) * 1_000
        )
        return _session_move(
            store,
            actor,
            code,
            allowed_from=("active",),
            target=target,
            audit_action=f"charge.{target}",
            audit_detail=(
                f"delivered {delivered_wh} Wh exported {exported_wh} Wh" f" cost {cost} milli-cents"
            ),
            extra={
                "ends_at": format_instant(ends),
                "energy_delivered_wh": delivered_wh,
                "energy_exported_wh": exported_wh,
                "cost_milli_cents": cost,
                "soc_end_bp": soc_end_bp,
                "closed_by": actor,
            },
        )


def _closer(target: str) -> Callable[..., Payload]:
    """Complete/interrupt leaf: one signature, target fixed."""

    def close(
        store: Store,
        actor: str,
        code: str,
        *,
        ends_at: str,
        delivered_wh: int = 0,
        exported_wh: int = 0,
        soc_end_bp: int,
    ) -> Payload:
        return _close_session(
            store,
            actor,
            code,
            target=target,
            ends_at=ends_at,
            delivered_wh=delivered_wh,
            exported_wh=exported_wh,
            soc_end_bp=soc_end_bp,
        )

    close.__name__ = f"{target}_session"
    return close


complete_session = _closer("completed")
interrupt_session = _closer("interrupted")


def cancel_session(store: Store, actor: str, code: str, *, at: str | None = None) -> Payload:
    """Cancel an active session that moved no recorded energy."""
    from solvara.timeutil import now_stamp

    stamp = format_instant(parse_instant(at, "at")) if at else now_stamp()
    with store.transaction():
        row = session_row(store, code)
        if stamp <= str(row["starts_at"]):
            raise ValidationError(
                f"cancel time {stamp} must be after starts_at {row['starts_at']}",
                code="bad_period",
            )
        return _session_move(
            store,
            actor,
            code,
            allowed_from=("active",),
            target="cancelled",
            audit_action="charge.cancelled",
            extra={"ends_at": stamp, "closed_by": actor},
        )
