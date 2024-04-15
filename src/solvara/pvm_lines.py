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

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_bp, require_positive

TECHNOLOGIES = ("mono_perc", "topcon", "hjt", "backcontact", "thin_film")
LINE_STATUSES = ("draft", "active", "suspended", "retired")
LINE_TRANSITIONS = entity.DRAFT_ACTIVE_LIFECYCLE
STATION_KINDS = (
    "cell_sorting",
    "stringer",
    "layup",
    "laminator",
    "framing",
    "junction_box",
    "flash_test",
    "el_inspection",
    "packing",
)
STATION_STATUSES = ("planned", "active", "maintenance", "retired")
STATION_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE

_LINE_SELECT = (
    "SELECT pvm_lines.*, sites.code AS site_code FROM pvm_lines"
    " JOIN sites ON sites.id = pvm_lines.site_id"
)
_LINE_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "technology",
    "capacity_modules_per_day",
    "target_yield_bp",
    entity.bp_field("target_yield_percent", "target_yield_bp"),
    "status",
    "opened_on",
    "created_by",
    *entity.SPEC_TAIL,
)
line_row = entity.row_lookup(_LINE_SELECT, "pvm_lines", "production line")

_STATION_SELECT = (
    "SELECT pvm_stations.*, pvm_lines.code AS line_code,"
    " pvm_lines.status AS line_status, sites.code AS site_code"
    " FROM pvm_stations"
    " JOIN pvm_lines ON pvm_lines.id = pvm_stations.line_id"
    " JOIN sites ON sites.id = pvm_lines.site_id"
)
_STATION_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    ("site", "site_code"),
    "name",
    "kind",
    "sequence",
    "throughput_per_hour",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
station_row = entity.row_lookup(_STATION_SELECT, "pvm_stations", "station")

require_active_line = entity.status_guard(
    line_row,
    "production line",
    forbidden={"retired": ("line_retired", "is retired")},
    required=("active", "line_not_active", "; production needs an active line"),
)
require_live_station = entity.status_guard(
    station_row,
    "station",
    forbidden={"retired": ("station_retired", "is retired")},
)


def present_line(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LINE_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM pvm_stations WHERE line_id = ?"
            "   AND status != 'retired') AS stations,"
            " (SELECT COUNT(*) FROM pvm_stations WHERE line_id = ?"
            "   AND status = 'active') AS active_stations,"
            " (SELECT COUNT(*) FROM pvm_batches WHERE line_id = ?)"
            "   AS batches,"
            " (SELECT COUNT(*) FROM pvm_batches WHERE line_id = ?"
            "   AND status IN ('in_production','qc_hold')) AS open_batches,"
            " (SELECT COALESCE(SUM(planned_modules), 0) FROM pvm_batches"
            "   WHERE line_id = ? AND status != 'cancelled')"
            "   AS planned_modules,"
            " (SELECT COALESCE(SUM(passed_modules), 0) FROM pvm_flash_tests"
            "   JOIN pvm_batches ON pvm_batches.id = pvm_flash_tests.batch_id"
            "   WHERE pvm_batches.line_id = ?"
            "   AND pvm_flash_tests.status = 'verified') AS passed_modules,"
            " (SELECT COALESCE(SUM(sample_modules), 0) FROM pvm_flash_tests"
            "   JOIN pvm_batches ON pvm_batches.id = pvm_flash_tests.batch_id"
            "   WHERE pvm_batches.line_id = ?"
            "   AND pvm_flash_tests.status = 'verified') AS tested_modules",
            (row["id"],) * 7,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "stations",
            "active_stations",
            "batches",
            "open_batches",
            "planned_modules",
            "passed_modules",
            "tested_modules",
        )
    )
    presented["yield_bp"] = ratio_bp(presented["passed_modules"], presented["tested_modules"])
    presented["yield_below_target"] = bool(
        presented["yield_bp"] is not None and presented["yield_bp"] < int(row["target_yield_bp"])
    )
    return presented


get_line = entity.derived_presenter(line_row, present_line)
list_lines = entity.presenting_lister(
    "list_lines",
    _LINE_SELECT,
    _LINE_SPEC,
    "pvm_lines.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "pvm_lines.status", validate.choice_filter(LINE_STATUSES, "status")),
        (
            "technology",
            "pvm_lines.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
    get_line,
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


def set_line_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> active (stamps opened_on) / suspended / retired."""
    target = validate.require_choice(status, LINE_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = line_row(store, code)
        entity.check_transition(
            "production line", code, str(row["status"]), target, LINE_TRANSITIONS
        )
        _line_status_guard(store, code, target)(row)
        extra: dict[str, object] = {}
        if target == "active" and row["opened_on"] is None:
            extra = {"opened_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="pvm_lines",
            label="production line",
            row=row,
            target=target,
            transitions=LINE_TRANSITIONS,
            audit_action="pvline.status",
            entity="pvm_line",
            extra=extra,
        )
        return get_line(store, code)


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


def _station_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["line_status"] == "retired":
            raise errors.ConflictError(
                f"production line {row['line_code']} is retired",
                code="line_retired",
            )
        if target == "retired":
            open_defect = store.fetch_one(
                "SELECT code FROM pvm_defects WHERE station_id = ?"
                " AND status IN ('open','contained') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if open_defect is not None:
                raise errors.ConflictError(
                    f"station {code} still has open defect" f" {open_defect['code']}",
                    code="station_defects_open",
                )

    return guard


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
