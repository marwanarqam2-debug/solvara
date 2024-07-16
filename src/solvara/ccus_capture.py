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
from solvara.timeutil import day_or_today
from solvara.units import (
    format_tonnes,
    ratio_bp,
    require_bp,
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
PLANNED_STATUSES: tuple[str, ...] = ("planned", "active", "maintenance", "retired")
PLANNED_TRANSITIONS: dict[str, tuple[str, ...]] = entity.PLANNED_ACTIVE_LIFECYCLE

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


from solvara.ccus_records import RECORD_STATUSES as RECORD_STATUSES  # noqa: E402
from solvara.ccus_records import RECORD_TRANSITIONS as RECORD_TRANSITIONS  # noqa: E402
from solvara.ccus_records import add_record as add_record  # noqa: E402
from solvara.ccus_records import get_record as get_record  # noqa: E402
from solvara.ccus_records import list_records as list_records  # noqa: E402
from solvara.ccus_records import present_record as present_record  # noqa: E402
from solvara.ccus_records import record_row as record_row  # noqa: E402
from solvara.ccus_records import set_record_status as set_record_status  # noqa: E402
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
