"""PV module production lines and their process stations.

A line is one module factory line at a site, carrying its cell
technology, nameplate throughput in modules per day and the yield
target (basis points of started modules that must pass flash test)
quality reporting judges it against. A line registers draft, opens
active, and may suspend and retire; retirement is refused while a
batch is still in production or on QC hold, so work in progress is
never orphaned by closing its line.

Stations are the ordered process steps on a line — cell sorting,
stringer, layup, laminator, framing, junction box, flash test, EL
inspection, packing. Each live station holds a unique sequence
position on its line, so the process order is always unambiguous,
and a station's hourly throughput may not promise more than the
line's daily capacity over a 24-hour day.
"""

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.entity_decisions import retirement_guard
from solvara.entity_setters import OpenedDecision, opened_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_bp, require_positive

from solvara.pvm_lines_records import (
    TECHNOLOGIES as TECHNOLOGIES,
    LINE_STATUSES as LINE_STATUSES,
    LINE_TRANSITIONS as LINE_TRANSITIONS,
    STATION_KINDS as STATION_KINDS,
    STATION_STATUSES as STATION_STATUSES,
    STATION_TRANSITIONS as STATION_TRANSITIONS,
    _LINE_SELECT as _LINE_SELECT,
    _LINE_SPEC as _LINE_SPEC,
    line_row as line_row,
    _STATION_SELECT as _STATION_SELECT,
    _STATION_SPEC as _STATION_SPEC,
    station_row as station_row,
    require_active_line as require_active_line,
    require_live_station as require_live_station,
    present_line as present_line,
    get_line as get_line,
    list_lines as list_lines,
)


def add_line(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    technology: str,
    capacity_modules_per_day: int,
    target_yield_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    technology = validate.require_choice(technology, TECHNOLOGIES, "technology")
    require_positive(capacity_modules_per_day, "capacity_modules_per_day")
    require_bp(target_yield_bp, "target_yield", positive=True)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="pvm_lines",
            label="production line",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "technology": technology,
                "capacity_modules_per_day": capacity_modules_per_day,
                "target_yield_bp": target_yield_bp,
                "status": "draft",
                "opened_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="pvline.add",
            entity="pvm_line",
            detail=f"{technology} line {name} at {site_code}",
            present_row=lambda s, c: get_line(s, c),
        )


def _line_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "retired":
            open_batch = store.fetch_one(
                "SELECT code FROM pvm_batches WHERE line_id = ?"
                " AND status IN ('in_production','qc_hold')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_batch is not None:
                raise errors.ConflictError(
                    f"production line {code} still has open batch" f" {open_batch['code']}",
                    code="line_batches_open",
                )

    return guard


_LINE_DECISION = OpenedDecision(
    audit_action="pvline.status",
    entity="pvm_line",
    label="production line",
    table="pvm_lines",
    transitions=LINE_TRANSITIONS,
)


set_line_status = opened_status_setter(
    LINE_STATUSES,
    lookup=line_row,
    get_one=get_line,
    decision=_LINE_DECISION,
    guard_factory=_line_status_guard,
)


def present_station(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _STATION_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM pvm_flash_tests WHERE station_id = ?"
            "   AND status = 'verified') AS verified_flash_tests,"
            " (SELECT COUNT(*) FROM pvm_defects WHERE station_id = ?"
            "   AND status IN ('open','contained')) AS open_defects,"
            " (SELECT COALESCE(SUM(quantity), 0) FROM pvm_defects"
            "   WHERE station_id = ? AND status IN ('open','contained'))"
            "   AS open_defect_modules",
            (row["id"],) * 3,
        )
    )
    presented.update(
        entity.int_totals(totals, "verified_flash_tests", "open_defects", "open_defect_modules")
    )
    presented["daily_capacity"] = int(row["throughput_per_hour"]) * 24
    return presented


get_station = entity.derived_presenter(station_row, present_station)
list_stations = entity.presenting_lister(
    "list_stations",
    _STATION_SELECT,
    _STATION_SPEC,
    "pvm_lines.code, pvm_stations.sequence, pvm_stations.code",
    (
        ("line_code", "pvm_lines.code", validate.optional_code),
        ("kind", "pvm_stations.kind", validate.choice_filter(STATION_KINDS, "kind")),
        (
            "status",
            "pvm_stations.status",
            validate.choice_filter(STATION_STATUSES, "status"),
        ),
    ),
    get_station,
)


def add_station(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    name: str,
    kind: str,
    sequence: int,
    throughput_per_hour: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, STATION_KINDS, "kind")
    require_positive(sequence, "sequence")
    require_positive(throughput_per_hour, "throughput_per_hour")
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = line_row(store, line_code)
        if line["status"] == "retired":
            raise errors.ConflictError(
                f"production line {line_code} is retired", code="line_retired"
            )
        if throughput_per_hour * 24 > int(line["capacity_modules_per_day"]):
            raise errors.ValidationError(
                f"station throughput {throughput_per_hour}/h over 24h"
                f" exceeds line capacity"
                f" {line['capacity_modules_per_day']} modules/day",
                code="station_over_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM pvm_stations WHERE line_id = ? AND sequence = ?"
            " AND status != 'retired'",
            (line["id"], sequence),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"sequence {sequence} on line {line_code} already belongs"
                f" to station {clash['code']}",
                code="station_sequence_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="pvm_stations",
            label="station",
            values={
                "code": code,
                "line_id": line["id"],
                "name": name,
                "kind": kind,
                "sequence": sequence,
                "throughput_per_hour": throughput_per_hour,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="pvstation.add",
            entity="pvm_station",
            detail=f"{kind} station {name} on {line_code} at {sequence}",
            present_row=lambda s, c: get_station(s, c),
        )


_station_status_guard = retirement_guard(
    parent_status_column="line_status",
    parent_code_column="line_code",
    parent_label="production line",
    parent_terminal_status="retired",
    parent_error_code="line_retired",
    blocker_sql=(
        "SELECT code FROM pvm_defects WHERE station_id = ?"
        " AND status IN ('open','contained') ORDER BY code LIMIT 1"
    ),
    blocker_message="station {code} still has open defect {blocker}",
    blocker_error_code="station_defects_open",
)


set_station_status = entity.status_setter(
    STATION_STATUSES,
    table="pvm_stations",
    label="station",
    lookup=station_row,
    transitions=STATION_TRANSITIONS,
    audit_action="pvstation.status",
    entity="pvm_station",
    get_one=get_station,
    guard_factory=_station_status_guard,
)
