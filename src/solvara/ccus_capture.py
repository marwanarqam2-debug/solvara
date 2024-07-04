"""CCUS capture units, solvent/sorbent inventories, capture records.

A capture unit carries the promises later records are judged
against: design capacity in grams of CO2 per day, the capture-rate
target and the minimum stable load. Solvent and sorbent stocks live in
ccus_solvent, re-exported at the foot of this module. A daily capture record states flue-gas CO2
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
RECORD_STATUSES = ("draft", "confirmed", "locked")
RECORD_TRANSITIONS = entity.CONFIRMED_LOCKED_LIFECYCLE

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


from solvara.ccus_solvent import MOVE_KINDS as MOVE_KINDS  # noqa: E402
from solvara.ccus_solvent import MOVE_STATUSES as MOVE_STATUSES  # noqa: E402
from solvara.ccus_solvent import MOVE_TRANSITIONS as MOVE_TRANSITIONS  # noqa: E402
from solvara.ccus_solvent import SOLVENT_KINDS as SOLVENT_KINDS  # noqa: E402
from solvara.ccus_solvent import add_move as add_move  # noqa: E402
from solvara.ccus_solvent import add_stock as add_stock  # noqa: E402
from solvara.ccus_solvent import get_move as get_move  # noqa: E402
from solvara.ccus_solvent import get_stock as get_stock  # noqa: E402
from solvara.ccus_solvent import list_moves as list_moves  # noqa: E402
from solvara.ccus_solvent import list_stocks as list_stocks  # noqa: E402
from solvara.ccus_solvent import move_row as move_row  # noqa: E402
from solvara.ccus_solvent import present_stock as present_stock  # noqa: E402
from solvara.ccus_solvent import require_active_stock as require_active_stock  # noqa: E402
from solvara.ccus_solvent import set_move_status as set_move_status  # noqa: E402
from solvara.ccus_solvent import set_stock_status as set_stock_status  # noqa: E402
from solvara.ccus_solvent import stock_row as stock_row  # noqa: E402
