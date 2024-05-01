"""CCUS capture units, solvent/sorbent inventories, capture records.

A capture unit carries the promises later records are judged
against: design capacity in grams of CO2 per day, the capture-rate
target and the minimum stable load. Solvent and sorbent stocks hang
off a unit; their on-hand grams move only through second-person
confirmed receipt/consume/reclaim/dispose moves, with overfill and
underflow refused whole. A daily capture record states flue-gas CO2
and captured CO2 exactly — captured may not exceed flue gas or the
unit's daily design capacity — and confirmation is second-person,
locking final. All masses are integer grams, energy watt-hours,
shares basis points; nothing is clamped.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import (
    format_tonnes,
    half_up_div,
    mass_value_cents,
    ratio_bp,
    require_bp,
    require_non_negative,
    require_positive,
)

TECHNOLOGIES = (
    "amine",
    "membrane",
    "calcium_looping",
    "oxy_fuel",
    "direct_air",
    "solid_sorbent",
)
UNIT_STATUSES = ("draft", "active", "suspended", "retired")
UNIT_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
# Planned equipment lifecycle shared with stocks, wells and routes.
PLANNED_STATUSES = ("planned", "active", "maintenance", "retired")
PLANNED_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE
SOLVENT_KINDS = (
    "amine_solvent",
    "solid_sorbent",
    "activated_carbon",
    "membrane_module",
    "catalyst",
)
MOVE_KINDS = ("receipt", "consume", "reclaim", "dispose")
MOVE_STATUSES = ("draft", "confirmed", "void")
MOVE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}
RECORD_STATUSES = ("draft", "confirmed", "locked")
RECORD_TRANSITIONS = entity.CONFIRMED_LOCKED_LIFECYCLE
_INBOUND_MOVES = ("receipt", "reclaim")

_UNIT_SELECT = (
    "SELECT ccus_capture_units.*, sites.code AS site_code,"
    " sites.status AS site_status FROM ccus_capture_units"
    " JOIN sites ON sites.id = ccus_capture_units.site_id"
)
_UNIT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "technology",
    "capacity_grams_per_day",
    entity.tonnes_field("capacity_tonnes_per_day", "capacity_grams_per_day"),
    "capture_target_bp",
    entity.bp_field("capture_target_percent", "capture_target_bp"),
    "min_load_bp",
    entity.bp_field("min_load_percent", "min_load_bp"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_UNIT_SELECT, "ccus_capture_units", "capture unit")

require_live_unit = entity.status_guard(
    unit_row,
    "capture unit",
    forbidden={"retired": ("capture_unit_retired", "is retired")},
)
require_active_unit = entity.status_guard(
    unit_row,
    "capture unit",
    forbidden={"retired": ("capture_unit_retired", "is retired")},
    required=("active", "capture_unit_not_active", "; capture needs an active unit"),
)


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _UNIT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ccus_solvent_stocks WHERE unit_id = ?"
            "   AND status != 'retired') AS stocks,"
            " (SELECT COUNT(*) FROM ccus_solvent_stocks WHERE unit_id = ?"
            "   AND status = 'active' AND on_hand_grams <= reorder_grams)"
            "   AS below_reorder,"
            " (SELECT COALESCE(SUM(captured_grams), 0)"
            "   FROM ccus_capture_records WHERE unit_id = ?"
            "   AND status IN ('confirmed','locked')) AS captured,"
            " (SELECT COALESCE(SUM(flue_grams), 0)"
            "   FROM ccus_capture_records WHERE unit_id = ?"
            "   AND status IN ('confirmed','locked')) AS flue,"
            " (SELECT COUNT(*) FROM ccus_capture_records WHERE unit_id = ?"
            "   AND status = 'draft') AS draft_records",
            (row["id"],) * 5,
        )
    )
    presented["solvent_stock_count"] = int(totals["stocks"])
    presented["below_reorder_count"] = int(totals["below_reorder"])
    presented["captured_grams"] = int(totals["captured"])
    presented["captured_tonnes"] = format_tonnes(int(totals["captured"]))
    presented["capture_rate_bp"] = ratio_bp(int(totals["captured"]), int(totals["flue"]))
    rate = presented["capture_rate_bp"]
    presented["meets_target"] = isinstance(rate, int) and rate >= int(row["capture_target_bp"])
    presented["draft_record_count"] = int(totals["draft_records"])
    return presented


get_unit = entity.derived_presenter(unit_row, present_unit)
list_units = entity.presenting_lister(
    "list_units",
    _UNIT_SELECT,
    _UNIT_SPEC,
    "ccus_capture_units.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "ccus_capture_units.status", validate.choice_filter(UNIT_STATUSES, "status")),
        (
            "technology",
            "ccus_capture_units.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
    get_unit,
)


def add_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    technology: str,
    capacity_grams_per_day: int,
    capture_target_bp: int,
    min_load_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    technology = validate.require_choice(technology, TECHNOLOGIES, "technology")
    require_positive(capacity_grams_per_day, "capacity")
    if not 5000 <= capture_target_bp <= 10000:
        raise errors.ValidationError(
            "capture_target must be between 50% and 100%",
            code="capture_target_out_of_range",
        )
    require_bp(min_load_bp, "min_load", code="min_load_out_of_range")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ccus_capture_units",
            label="capture unit",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "technology": technology,
                "capacity_grams_per_day": capacity_grams_per_day,
                "capture_target_bp": capture_target_bp,
                "min_load_bp": min_load_bp,
                "status": "draft",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="ccusunit.add",
            entity="ccus_capture_unit",
            detail=f"{technology} capture unit at {site_code}",
            present_row=lambda s, c: get_unit(s, c),
        )


def _unit_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["site_status"] == "decommissioned":
            raise errors.ConflictError(
                f"site {row['site_code']} is decommissioned", code="site_closed"
            )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM ccus_solvent_stocks WHERE unit_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live solvent stock",
                    "capture_unit_stocks_live",
                ),
                (
                    "SELECT code FROM ccus_capture_records WHERE unit_id = ?"
                    " AND status = 'draft' ORDER BY code LIMIT 1",
                    "draft capture record",
                    "capture_unit_records_draft",
                ),
                (
                    "SELECT code FROM ccus_transport_routes WHERE unit_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live transport route",
                    "capture_unit_routes_live",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"capture unit {code} still has {label} {found['code']}", code=error
                    )

    return guard


def set_unit_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, UNIT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = unit_row(store, code)
        entity.check_transition("capture unit", code, str(row["status"]), target, UNIT_TRANSITIONS)
        _unit_guard(store, code, target)(row)
        extra: dict[str, object] = {}
        if target == "active" and row["commissioned_on"] is None:
            extra = {"commissioned_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccus_capture_units",
            label="capture unit",
            row=row,
            target=target,
            transitions=UNIT_TRANSITIONS,
            audit_action="ccusunit.status",
            entity="ccus_capture_unit",
            extra=extra,
        )
        return get_unit(store, code)


_STOCK_SELECT = (
    "SELECT ccus_solvent_stocks.*, ccus_capture_units.code AS unit_code,"
    " ccus_capture_units.status AS unit_status FROM ccus_solvent_stocks"
    " JOIN ccus_capture_units ON ccus_capture_units.id = ccus_solvent_stocks.unit_id"
)
_STOCK_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    "name",
    "kind",
    "capacity_grams",
    entity.tonnes_field("capacity_tonnes", "capacity_grams"),
    "on_hand_grams",
    entity.tonnes_field("on_hand_tonnes", "on_hand_grams"),
    "reorder_grams",
    entity.tonnes_field("reorder_tonnes", "reorder_grams"),
    "cost_cents_per_tonne",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
stock_row = entity.row_lookup(_STOCK_SELECT, "ccus_solvent_stocks", "solvent stock")
require_active_stock = entity.status_guard(
    stock_row,
    "solvent stock",
    forbidden={"retired": ("solvent_stock_retired", "is retired")},
    required=("active", "solvent_stock_not_active", "; stock moves need an active stock"),
)


def present_stock(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STOCK_SPEC)
    presented["fill_bp"] = ratio_bp(int(row["on_hand_grams"]), int(row["capacity_grams"]))
    presented["below_reorder"] = int(row["on_hand_grams"]) <= int(row["reorder_grams"])
    presented["value_cents"] = mass_value_cents(
        int(row["on_hand_grams"]), int(row["cost_cents_per_tonne"])
    )
    return presented


get_stock = entity.derived_presenter(stock_row, present_stock)
list_stocks = entity.presenting_lister(
    "list_stocks",
    _STOCK_SELECT,
    _STOCK_SPEC,
    "ccus_solvent_stocks.code",
    (
        ("unit_code", "ccus_capture_units.code", validate.optional_code),
        (
            "status",
            "ccus_solvent_stocks.status",
            validate.choice_filter(PLANNED_STATUSES, "status"),
        ),
        ("kind", "ccus_solvent_stocks.kind", validate.choice_filter(SOLVENT_KINDS, "kind")),
    ),
    get_stock,
)


def add_stock(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    name: str,
    kind: str,
    capacity_grams: int,
    reorder_grams: int,
    cost_cents_per_tonne: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, SOLVENT_KINDS, "kind")
    require_positive(capacity_grams, "capacity")
    require_non_negative(reorder_grams, "reorder")
    if reorder_grams > capacity_grams:
        raise errors.ValidationError(
            "reorder point exceeds stock capacity", code="reorder_exceeds_capacity"
        )
    require_non_negative(cost_cents_per_tonne, "cost")
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = require_live_unit(store, unit_code)
        return entity.create_row(
            store,
            actor,
            table="ccus_solvent_stocks",
            label="solvent stock",
            values={
                "code": code,
                "unit_id": unit["id"],
                "name": name,
                "kind": kind,
                "capacity_grams": capacity_grams,
                "on_hand_grams": 0,
                "reorder_grams": reorder_grams,
                "cost_cents_per_tonne": cost_cents_per_tonne,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ccussolvent.add",
            entity="ccus_solvent_stock",
            detail=f"{kind} stock at {unit_code}",
            present_row=lambda s, c: get_stock(s, c),
        )


def _stock_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["unit_status"] == "retired":
            raise errors.ConflictError(
                f"capture unit {row['unit_code']} is retired", code="capture_unit_retired"
            )
        if target == "retired":
            if int(row["on_hand_grams"]) > 0:
                raise errors.ConflictError(
                    f"solvent stock {code} still holds {row['on_hand_grams']} g",
                    code="solvent_stock_not_empty",
                )
            found = store.fetch_one(
                "SELECT code FROM ccus_solvent_moves WHERE stock_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"solvent stock {code} still has draft move {found['code']}",
                    code="solvent_stock_moves_draft",
                )

    return guard


set_stock_status = entity.status_setter(
    PLANNED_STATUSES,
    table="ccus_solvent_stocks",
    label="solvent stock",
    lookup=stock_row,
    transitions=PLANNED_TRANSITIONS,
    audit_action="ccussolvent.status",
    entity="ccus_solvent_stock",
    get_one=get_stock,
    guard_factory=_stock_guard,
)

_MOVE_SELECT = (
    "SELECT ccus_solvent_moves.*, ccus_solvent_stocks.code AS stock_code,"
    " ccus_capture_units.code AS unit_code FROM ccus_solvent_moves"
    " JOIN ccus_solvent_stocks ON ccus_solvent_stocks.id = ccus_solvent_moves.stock_id"
    " JOIN ccus_capture_units ON ccus_capture_units.id = ccus_solvent_stocks.unit_id"
)
_MOVE_SPEC: entity.Spec = (
    "code",
    ("stock", "stock_code"),
    ("unit", "unit_code"),
    "kind",
    "quantity_grams",
    entity.tonnes_field("quantity_tonnes", "quantity_grams"),
    "occurred_on",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
move_row = entity.row_lookup(_MOVE_SELECT, "ccus_solvent_moves", "solvent move")
get_move = entity.presenter(move_row, _MOVE_SPEC)
list_moves = entity.lister(
    "list_moves",
    _MOVE_SELECT,
    _MOVE_SPEC,
    "ccus_solvent_moves.occurred_on, ccus_solvent_moves.code",
    (
        ("stock_code", "ccus_solvent_stocks.code", validate.optional_code),
        ("unit_code", "ccus_capture_units.code", validate.optional_code),
        ("status", "ccus_solvent_moves.status", validate.choice_filter(MOVE_STATUSES, "status")),
        ("kind", "ccus_solvent_moves.kind", validate.choice_filter(MOVE_KINDS, "kind")),
    ),
)


def add_move(
    store: Store,
    actor: str,
    *,
    code: str,
    stock_code: str,
    kind: str,
    quantity_grams: int,
    occurred_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MOVE_KINDS, "kind")
    require_positive(quantity_grams, "quantity")
    day = parse_day(occurred_on, "occurred_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        stock = require_active_stock(store, stock_code)
        if quantity_grams > int(stock["capacity_grams"]):
            raise errors.ValidationError(
                f"{kind} of {quantity_grams} g exceeds stock {stock_code}"
                f" capacity {stock['capacity_grams']} g",
                code="move_exceeds_capacity",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_solvent_moves",
            label="solvent move",
            values={
                "code": code,
                "stock_id": stock["id"],
                "kind": kind,
                "quantity_grams": quantity_grams,
                "occurred_on": day,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="ccussolventmove.add",
            entity="ccus_solvent_move",
            detail=f"{kind} {quantity_grams} g at {stock_code}",
            present_row=lambda s, c: get_move(s, c),
        )


def set_move_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person, moves stock) / void."""
    target = validate.require_choice(status, MOVE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = move_row(store, code)
        entity.check_transition("solvent move", code, str(row["status"]), target, MOVE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"solvent move {code} was recorded by {actor};" " a second person must confirm it",
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on {row['occurred_on']}",
                    code="confirmed_before_occurred",
                )
            stock = require_active_stock(store, str(row["stock_code"]))
            on_hand, quantity = int(stock["on_hand_grams"]), int(row["quantity_grams"])
            if row["kind"] in _INBOUND_MOVES and on_hand + quantity > int(stock["capacity_grams"]):
                raise errors.ConflictError(
                    f"{row['kind']} of {quantity} g would overfill stock"
                    f" {row['stock_code']} ({on_hand} of {stock['capacity_grams']} g held)",
                    code="solvent_stock_overfill",
                )
            if row["kind"] not in _INBOUND_MOVES and quantity > on_hand:
                raise errors.ConflictError(
                    f"{row['kind']} of {quantity} g exceeds stock"
                    f" {row['stock_code']} on hand {on_hand} g",
                    code="solvent_stock_underflow",
                )
            delta = quantity if row["kind"] in _INBOUND_MOVES else -quantity
            store.execute(
                "UPDATE ccus_solvent_stocks SET on_hand_grams = on_hand_grams + ?" " WHERE id = ?",
                (delta, stock["id"]),
            )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccus_solvent_moves",
            label="solvent move",
            row=row,
            target=target,
            transitions=MOVE_TRANSITIONS,
            audit_action="ccussolventmove.status",
            entity="ccus_solvent_move",
            extra=extra,
        )
        return get_move(store, code)


_RECORD_SELECT = (
    "SELECT ccus_capture_records.*, ccus_capture_units.code AS unit_code,"
    " ccus_capture_units.capture_target_bp AS target_bp,"
    " ccus_capture_units.capacity_grams_per_day AS capacity_grams_per_day"
    " FROM ccus_capture_records"
    " JOIN ccus_capture_units ON ccus_capture_units.id = ccus_capture_records.unit_id"
)
_RECORD_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    "period_on",
    "flue_grams",
    entity.tonnes_field("flue_tonnes", "flue_grams"),
    "captured_grams",
    entity.tonnes_field("captured_tonnes", "captured_grams"),
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "solvent_grams",
    entity.tonnes_field("solvent_tonnes", "solvent_grams"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
record_row = entity.row_lookup(_RECORD_SELECT, "ccus_capture_records", "capture record")


def present_record(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _RECORD_SPEC)
    rate = ratio_bp(int(row["captured_grams"]), int(row["flue_grams"]))
    presented["capture_rate_bp"] = rate
    presented["meets_target"] = rate is not None and rate >= int(row["target_bp"])
    presented["utilisation_bp"] = ratio_bp(
        int(row["captured_grams"]), int(row["capacity_grams_per_day"])
    )
    # Watt-hours per tonne captured, exact integer division half-up.
    presented["energy_wh_per_tonne"] = (
        half_up_div(int(row["energy_wh"]) * 1_000_000, int(row["captured_grams"]))
        if int(row["captured_grams"]) > 0
        else None
    )
    return presented


get_record = entity.derived_presenter(record_row, present_record)
list_records = entity.presenting_lister(
    "list_records",
    _RECORD_SELECT,
    _RECORD_SPEC,
    "ccus_capture_records.period_on, ccus_capture_records.code",
    (
        ("unit_code", "ccus_capture_units.code", validate.optional_code),
        (
            "status",
            "ccus_capture_records.status",
            validate.choice_filter(RECORD_STATUSES, "status"),
        ),
    ),
    get_record,
)


def add_record(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    period_on: str,
    flue_grams: int,
    captured_grams: int,
    energy_wh: int,
    solvent_grams: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    day = parse_day(period_on, "period_on").isoformat()
    require_positive(flue_grams, "flue")
    require_non_negative(captured_grams, "captured")
    require_non_negative(energy_wh, "energy")
    require_non_negative(solvent_grams, "solvent")
    if captured_grams > flue_grams:
        raise errors.ValidationError(
            f"captured {captured_grams} g exceeds flue-gas CO2 {flue_grams} g",
            code="captured_exceeds_flue",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = require_active_unit(store, unit_code)
        if captured_grams > int(unit["capacity_grams_per_day"]):
            raise errors.ValidationError(
                f"captured {captured_grams} g exceeds unit {unit_code} daily"
                f" capacity {unit['capacity_grams_per_day']} g",
                code="captured_exceeds_capacity",
            )
        existing = store.fetch_one(
            "SELECT code FROM ccus_capture_records WHERE unit_id = ? AND period_on = ?",
            (unit["id"], day),
        )
        if existing is not None:
            raise errors.ConflictError(
                f"capture unit {unit_code} already has record {existing['code']} on {day}",
                code="capture_record_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="ccus_capture_records",
            label="capture record",
            values={
                "code": code,
                "unit_id": unit["id"],
                "period_on": day,
                "flue_grams": flue_grams,
                "captured_grams": captured_grams,
                "energy_wh": energy_wh,
                "solvent_grams": solvent_grams,
                "status": "draft",
                "created_by": actor,
                "confirmed_by": None,
                "confirmed_on": None,
                "note": note,
            },
            audit_action="ccuscapture.add",
            entity="ccus_capture_record",
            detail=f"{captured_grams} g captured at {unit_code} on {day}",
            present_row=lambda s, c: get_record(s, c),
        )


def set_record_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person) -> locked."""
    target = validate.require_choice(status, RECORD_STATUSES, "status")
    return entity.confirmed_lifecycle(
        store,
        actor,
        lookup=record_row,
        code=code,
        target=target,
        transitions=RECORD_TRANSITIONS,
        table="ccus_capture_records",
        label="capture record",
        entity="ccus_capture_record",
        audit_action="ccuscapture.status",
        present_row=get_record,
        period_column="period_on",
        period_label="period_on",
        on=on,
    )
