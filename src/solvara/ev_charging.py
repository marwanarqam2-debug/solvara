"""Charging sessions and vehicle-to-grid dispatches.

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
at the charge price minus exported energy at the export price.

A V2G dispatch commits a vehicle/charger pair to export at a stated
power over a window; a second person dispatches it, and completion
records delivered energy (never above the commitment) and revenue.
"""

from __future__ import annotations

from solvara import entity
from solvara.errors import ConflictError, ValidationError
from solvara.ev_fleet import charger_row, live_blocker, vehicle_row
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
DISPATCH_STATUSES = ("scheduled", "dispatched", "completed", "failed", "cancelled")
# State-of-charge movement may lag net energy by charging losses and
# gauge rounding; a fifth of the pack is the plausibility allowance.
SOC_TOLERANCE_BP = 2_000

_SESSION_SELECT = (
    "SELECT charging_sessions.*, ev_chargers.code AS charger_code,"
    " ev_chargers.site_id AS charger_site_id, sites.code AS site_code,"
    " ev_vehicles.code AS vehicle_code, ev_vehicles.fleet_name AS fleet_name"
    " FROM charging_sessions"
    " JOIN ev_chargers ON ev_chargers.id = charging_sessions.charger_id"
    " JOIN sites ON sites.id = ev_chargers.site_id"
    " JOIN ev_vehicles ON ev_vehicles.id = charging_sessions.vehicle_id"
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
        ("vehicle_code", "ev_vehicles.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("status", "charging_sessions.status", choice_filter(SESSION_STATUSES, "status")),
    ),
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
    price_micro_cents_per_kwh: int | None = None,
    export_price_micro_cents_per_kwh: int | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    require_bp(soc_start_bp, "soc_start")
    starts = format_instant(parse_instant(starts_at, "starts_at"))
    if export_price_micro_cents_per_kwh is not None:
        require_non_negative(export_price_micro_cents_per_kwh, "export_price")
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
        tariff_id, reference, price = _resolve_price(
            store, charger, starts, tariff_code, price_micro_cents_per_kwh
        )
        export_price = (
            price
            if export_price_micro_cents_per_kwh is None
            else (export_price_micro_cents_per_kwh)
        )
        return entity.create_row(
            store,
            actor,
            table="charging_sessions",
            label="charging session",
            values={
                "code": code,
                "charger_id": charger["id"],
                "vehicle_id": vehicle["id"],
                "starts_at": starts,
                "tariff_id": tariff_id,
                "tariff_reference": reference,
                "price_micro_cents_per_kwh": price,
                "export_price_micro_cents_per_kwh": export_price,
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
            limit_w=min(int(charger["max_power_w"]), int(vehicle["max_charge_w"])),
            seconds=seconds,
        )
        _check_energy_window(
            label="exported energy",
            wh=exported_wh,
            limit_w=min(int(charger["max_power_w"]), int(vehicle["max_discharge_w"])),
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
        cost = energy_value_milli_cents(
            delivered_wh, int(row["price_micro_cents_per_kwh"])
        ) - energy_value_milli_cents(exported_wh, int(row["export_price_micro_cents_per_kwh"]))
        entity.set_status(
            store,
            actor,
            table="charging_sessions",
            label="charging session",
            current_row=row,
            allowed_from=("active",),
            target=target,
            entity="charging_session",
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
        return get_session(store, code)


def complete_session(
    store: Store,
    actor: str,
    code: str,
    *,
    ends_at: str,
    delivered_wh: int,
    exported_wh: int = 0,
    soc_end_bp: int,
) -> Payload:
    return _close_session(
        store,
        actor,
        code,
        target="completed",
        ends_at=ends_at,
        delivered_wh=delivered_wh,
        exported_wh=exported_wh,
        soc_end_bp=soc_end_bp,
    )


def interrupt_session(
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
        target="interrupted",
        ends_at=ends_at,
        delivered_wh=delivered_wh,
        exported_wh=exported_wh,
        soc_end_bp=soc_end_bp,
    )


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
        entity.set_status(
            store,
            actor,
            table="charging_sessions",
            label="charging session",
            current_row=row,
            allowed_from=("active",),
            target="cancelled",
            entity="charging_session",
            audit_action="charge.cancelled",
            extra={"ends_at": stamp, "closed_by": actor},
        )
        return get_session(store, code)


_DISPATCH_SELECT = (
    "SELECT v2g_dispatches.*, ev_vehicles.code AS vehicle_code,"
    " ev_vehicles.fleet_name AS fleet_name, ev_chargers.code AS charger_code,"
    " sites.code AS site_code FROM v2g_dispatches"
    " JOIN ev_vehicles ON ev_vehicles.id = v2g_dispatches.vehicle_id"
    " JOIN ev_chargers ON ev_chargers.id = v2g_dispatches.charger_id"
    " JOIN sites ON sites.id = ev_chargers.site_id"
)


def _committed_wh(row: Row) -> int:
    start = parse_instant(str(row["starts_at"]), "starts_at")
    end = parse_instant(str(row["ends_at"]), "ends_at")
    return half_up_div(int(row["committed_w"]) * int((end - start).total_seconds()), 3_600)


_DISPATCH_SPEC: entity.Spec = (
    "code",
    ("vehicle", "vehicle_code"),
    ("charger", "charger_code"),
    ("site", "site_code"),
    "fleet_name",
    "starts_at",
    "ends_at",
    "committed_w",
    entity.kw_field("committed_kw", "committed_w"),
    ("committed_wh", _committed_wh),
    "delivered_wh",
    entity.kwh_field("delivered_kwh", "delivered_wh"),
    (
        "fulfilment_bp",
        lambda row: (
            half_up_div(int(row["delivered_wh"]) * 10_000, _committed_wh(row))
            if row["status"] == "completed" and _committed_wh(row)
            else None
        ),
    ),
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "revenue_milli_cents",
    (
        "revenue_cents",
        lambda row: half_up_div(int(row["revenue_milli_cents"]), 1_000),
    ),
    (
        "revenue_usd",
        lambda row: format_cents(half_up_div(int(row["revenue_milli_cents"]), 1_000)),
    ),
    "status",
    "created_by",
    "approved_by",
    "approved_at",
    "closed_by",
    *entity.SPEC_TAIL,
)
dispatch_row = entity.row_lookup(_DISPATCH_SELECT, "v2g_dispatches", "v2g dispatch")
get_dispatch = entity.presenter(dispatch_row, _DISPATCH_SPEC)
list_dispatches = entity.lister(
    "list_dispatches",
    _DISPATCH_SELECT,
    _DISPATCH_SPEC,
    "v2g_dispatches.starts_at, v2g_dispatches.code",
    (
        ("vehicle_code", "ev_vehicles.code", optional_code),
        ("charger_code", "ev_chargers.code", optional_code),
        ("site_code", "sites.code", optional_code),
        ("status", "v2g_dispatches.status", choice_filter(DISPATCH_STATUSES, "status")),
    ),
)


def add_dispatch(
    store: Store,
    actor: str,
    *,
    code: str,
    vehicle_code: str,
    charger_code: str,
    starts_at: str,
    ends_at: str,
    committed_w: int,
    price_micro_cents_per_kwh: int,
    note: str = "",
) -> Payload:
    code = require_code(code)
    starts = parse_instant(starts_at, "starts_at")
    ends = parse_instant(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("dispatch window end must be after its start", code="bad_period")
    if committed_w <= 0:
        raise ValidationError("committed power must be positive", code="non_positive_value")
    require_non_negative(price_micro_cents_per_kwh, "price")
    with store.transaction():
        vehicle = vehicle_row(store, vehicle_code)
        charger = charger_row(store, charger_code)
        if not vehicle["v2g_capable"]:
            raise ConflictError(
                f"ev vehicle {vehicle_code} is not v2g-capable", code="vehicle_not_v2g"
            )
        if not charger["bidirectional"]:
            raise ConflictError(
                f"ev charger {charger_code} is not bidirectional",
                code="charger_not_bidirectional",
            )
        if vehicle["status"] != "active":
            raise ConflictError(
                f"ev vehicle {vehicle_code} is {vehicle['status']}",
                code="vehicle_not_active",
            )
        if charger["status"] in ("faulted", "maintenance", "decommissioned"):
            raise ConflictError(
                f"ev charger {charger_code} is {charger['status']}",
                code="charger_not_available",
            )
        ceiling = min(int(charger["max_power_w"]), int(vehicle["max_discharge_w"]))
        if committed_w > ceiling:
            raise ValidationError(
                f"committed {committed_w} W exceeds the pair ceiling {ceiling} W",
                code="commitment_above_ceiling",
            )
        clash = store.fetch_one(
            "SELECT code FROM v2g_dispatches"
            " WHERE status IN ('scheduled','dispatched')"
            " AND starts_at < ? AND ? < ends_at"
            " AND (vehicle_id = ? OR charger_id = ?) ORDER BY code LIMIT 1",
            (
                format_instant(ends),
                format_instant(starts),
                vehicle["id"],
                charger["id"],
            ),
        )
        if clash is not None:
            raise ConflictError(
                f"dispatch window overlaps live dispatch {clash['code']}",
                code="dispatch_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="v2g_dispatches",
            label="v2g dispatch",
            values={
                "code": code,
                "vehicle_id": vehicle["id"],
                "charger_id": charger["id"],
                "starts_at": format_instant(starts),
                "ends_at": format_instant(ends),
                "committed_w": committed_w,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "status": "scheduled",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="v2g.add",
            entity="v2g_dispatch",
            detail=(
                f"{vehicle_code} via {charger_code} {committed_w} W"
                f" {format_instant(starts)}..{format_instant(ends)}"
            ),
            present_row=lambda s, c: get_dispatch(s, c),
        )


_dispatch_move = entity.transition_binder(
    dispatch_row,
    spec=_DISPATCH_SPEC,
    table="v2g_dispatches",
    label="v2g dispatch",
    entity="v2g_dispatch",
)


def dispatch_dispatch(store: Store, actor: str, code: str, *, at: str | None = None) -> Payload:
    """Approve and dispatch: the scheduler cannot approve their own."""
    from solvara.timeutil import now_stamp

    stamp = format_instant(parse_instant(at, "at")) if at else now_stamp()

    def guard(row: Row) -> None:
        entity.require_second_person(
            row["created_by"],
            actor,
            f"v2g dispatch {code} was scheduled by {actor}; a second person must dispatch it",
        )
        charger = charger_row(store, str(row["charger_code"]))
        vehicle = vehicle_row(store, str(row["vehicle_code"]))
        if charger["status"] != "available":
            raise ConflictError(
                f"ev charger {row['charger_code']} is {charger['status']} at dispatch",
                code="charger_not_available",
            )
        if vehicle["status"] != "active":
            raise ConflictError(
                f"ev vehicle {row['vehicle_code']} is {vehicle['status']} at dispatch",
                code="vehicle_not_active",
            )

    return _dispatch_move(
        store,
        actor,
        code,
        allowed_from=("scheduled",),
        target="dispatched",
        audit_action="v2g.dispatch",
        guard=guard,
        extra={"approved_by": actor, "approved_at": stamp},
    )


def complete_dispatch(store: Store, actor: str, code: str, *, delivered_wh: int) -> Payload:
    require_non_negative(delivered_wh, "delivered")

    def guard(row: Row) -> None:
        committed = _committed_wh(row)
        if delivered_wh > committed:
            raise ValidationError(
                f"delivered {delivered_wh} Wh exceeds the committed {committed} Wh",
                code="delivery_above_commitment",
            )
        vehicle = vehicle_row(store, str(row["vehicle_code"]))
        if delivered_wh > int(vehicle["battery_capacity_wh"]):
            raise ValidationError(
                f"delivered {delivered_wh} Wh exceeds the vehicle pack"
                f" {vehicle['battery_capacity_wh']} Wh",
                code="delivery_above_capacity",
            )

    def extra(row: Row) -> dict[str, object]:
        return {
            "delivered_wh": delivered_wh,
            "revenue_milli_cents": energy_value_milli_cents(
                delivered_wh, int(row["price_micro_cents_per_kwh"])
            ),
            "closed_by": actor,
        }

    return _dispatch_move(
        store,
        actor,
        code,
        allowed_from=("dispatched",),
        target="completed",
        audit_action="v2g.completed",
        guard=guard,
        extra=extra,
        audit_detail=f"delivered {delivered_wh} Wh",
    )


def fail_dispatch(store: Store, actor: str, code: str) -> Payload:
    return _dispatch_move(
        store,
        actor,
        code,
        allowed_from=("dispatched",),
        target="failed",
        audit_action="v2g.failed",
        extra={"closed_by": actor},
    )


def cancel_dispatch(store: Store, actor: str, code: str) -> Payload:
    return _dispatch_move(
        store,
        actor,
        code,
        allowed_from=("scheduled", "dispatched"),
        target="cancelled",
        audit_action="v2g.cancelled",
        extra={"closed_by": actor},
    )
