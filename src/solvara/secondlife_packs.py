"""Retired pack intake, state-of-health grading, modules, tests.

A retired pack arrives with its original nameplate capacity and
module count; nothing about its health is assumed. A grade
assessment measures remaining capacity exactly, derives state of
health in basis points and a grade band from it, and only a
second-person verification moves the pack to graded (or rejected
when the band is reject). Modules are harvested only from graded
packs, bounded by the pack's module count and original capacity,
and a module's usable watt-hours come only from a verified
capacity test, never from its nominal rating. All capacities are
integer watt-hours, shares basis points; nothing is clamped.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_bp, format_kwh, require_non_negative, require_positive

SOURCES = ("ev_fleet", "stationary_storage", "warranty_return", "decommissioned_asset")
CHEMISTRIES = ("lfp", "nmc", "nca", "lmo", "lead_acid")
PACK_STATUSES = (
    "received",
    "quarantine",
    "testing",
    "graded",
    "repurposing",
    "repurposed",
    "rejected",
    "recycled",
)
PACK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("quarantine", "testing", "rejected", "recycled"),
    "quarantine": ("testing", "rejected", "recycled"),
    "testing": ("quarantine", "graded", "rejected", "recycled"),
    "graded": ("repurposing", "rejected", "recycled"),
    "repurposing": ("graded", "repurposed"),
    "repurposed": (),
    "rejected": ("recycled",),
    "recycled": (),
}


def grade_for_soh(soh_bp: int) -> str:
    """Grade band for a state of health: A >= 80%, then 70/60/50."""
    for floor, grade in ((8000, "A"), (7000, "B"), (6000, "C"), (5000, "D")):
        if soh_bp >= floor:
            return grade
    return "reject"


def grade_rank(grade: str) -> int:
    """Rank for minimum-grade comparisons; reject ranks below D."""
    return {"A": 4, "B": 3, "C": 2, "D": 1, "reject": 0}[grade]


_PACK_SELECT = (
    "SELECT sl_packs.*, sites.code AS site_code,"
    " sites.status AS site_status FROM sl_packs"
    " JOIN sites ON sites.id = sl_packs.site_id"
)
_PACK_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "source",
    "chemistry",
    "manufacturer",
    "original_capacity_wh",
    entity.kwh_field("original_capacity_kwh", "original_capacity_wh"),
    "module_count",
    "received_on",
    "acquisition_cost_cents",
    entity.cents_field("acquisition_cost_usd", "acquisition_cost_cents"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
pack_row = entity.row_lookup(_PACK_SELECT, "sl_packs", "retired pack")
require_live_pack = entity.status_guard(
    pack_row,
    "retired pack",
    forbidden={
        "repurposed": ("pack_repurposed", "is already repurposed"),
        "recycled": ("pack_recycled", "is already recycled"),
    },
)


def latest_verified_grade(store: Store, pack_id: object) -> Row | None:
    return store.fetch_one(
        "SELECT * FROM sl_grades WHERE pack_id = ? AND status = 'verified'"
        " ORDER BY assessed_on DESC, id DESC LIMIT 1",
        (pack_id,),
    )


def open_critical_incident(
    store: Store, *, pack_id: object = None, deployment_id: object = None
) -> Row | None:
    column = "pack_id" if pack_id is not None else "deployment_id"
    value = pack_id if pack_id is not None else deployment_id
    return store.fetch_one(
        f"SELECT code FROM sl_incidents WHERE {column} = ?"  # noqa: S608
        " AND severity = 'critical'"
        " AND status IN ('reported','investigating','contained','resolved')"
        " ORDER BY code LIMIT 1",
        (value,),
    )


def present_pack(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PACK_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM sl_modules WHERE pack_id = ?) AS modules,"
            " (SELECT COUNT(*) FROM sl_modules WHERE pack_id = ?"
            "   AND status IN ('passed','allocated','installed')) AS usable,"
            " (SELECT COALESCE(SUM(usable_wh), 0) FROM sl_modules"
            "   WHERE pack_id = ?) AS usable_wh,"
            " (SELECT COUNT(*) FROM sl_incidents WHERE pack_id = ?"
            "   AND status != 'closed') AS open_incident_count",
            (row["id"],) * 4,
        )
    )
    presented.update(
        entity.int_totals(totals, "modules", "usable", "usable_wh", "open_incident_count")
    )
    presented["module_count_harvested"] = presented.pop("modules")
    presented["usable_module_count"] = presented.pop("usable")
    presented["usable_capacity_kwh"] = format_kwh(int(presented["usable_wh"]))
    grade = latest_verified_grade(store, row["id"])
    presented["grade"] = grade["grade"] if grade else None
    presented["soh_bp"] = int(grade["soh_bp"]) if grade else None
    presented["soh_percent"] = format_bp(int(grade["soh_bp"])) if grade else None
    return presented


get_pack = entity.derived_presenter(pack_row, present_pack)
list_packs = entity.presenting_lister(
    "list_packs",
    _PACK_SELECT,
    _PACK_SPEC,
    "sl_packs.received_on, sl_packs.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "sl_packs.status", validate.choice_filter(PACK_STATUSES, "status")),
        ("chemistry", "sl_packs.chemistry", validate.choice_filter(CHEMISTRIES, "chemistry")),
        ("source", "sl_packs.source", validate.choice_filter(SOURCES, "source")),
    ),
    get_pack,
)


def add_pack(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    source: str,
    chemistry: str,
    manufacturer: str,
    original_capacity_wh: int,
    module_count: int,
    received_on: str,
    acquisition_cost_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source = validate.require_choice(source, SOURCES, "source")
    chemistry = validate.require_choice(chemistry, CHEMISTRIES, "chemistry")
    manufacturer = validate.require_name(manufacturer, "manufacturer")
    require_positive(original_capacity_wh, "original_capacity")
    require_positive(module_count, "module_count")
    day = parse_day(received_on, "received_on").isoformat()
    require_non_negative(acquisition_cost_cents, "acquisition_cost")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="sl_packs",
            label="retired pack",
            values={
                "code": code,
                "site_id": site["id"],
                "source": source,
                "chemistry": chemistry,
                "manufacturer": manufacturer,
                "original_capacity_wh": original_capacity_wh,
                "module_count": module_count,
                "received_on": day,
                "acquisition_cost_cents": acquisition_cost_cents,
                "status": "received",
                "created_by": actor,
                "note": note,
            },
            audit_action="slpack.add",
            entity="sl_pack",
            detail=f"{chemistry} pack from {source} at {site_code}",
            present_row=lambda s, c: get_pack(s, c),
        )


def _pack_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "graded":
            grade = latest_verified_grade(store, row["id"])
            if grade is None or grade["grade"] == "reject":
                raise errors.ConflictError(
                    f"retired pack {code} has no verified non-reject grade",
                    code="pack_not_graded",
                )
        if target == "repurposing":
            incident = open_critical_incident(store, pack_id=row["id"])
            if incident is not None:
                raise errors.ConflictError(
                    f"retired pack {code} has open critical incident {incident['code']}",
                    code="pack_incident_open",
                )
        if target == "repurposed":
            left = store.fetch_one(
                "SELECT code FROM sl_modules WHERE pack_id = ?"
                " AND status IN ('harvested','testing','passed')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            placed = store.fetch_one(
                "SELECT code FROM sl_modules WHERE pack_id = ?"
                " AND status IN ('allocated','installed') LIMIT 1",
                (row["id"],),
            )
            if left is not None or placed is None:
                raise errors.ConflictError(
                    f"retired pack {code} still has unplaced modules"
                    + (f" such as {left['code']}" if left else ""),
                    code="pack_modules_unplaced",
                )
        if target == "recycled":
            done = store.fetch_one(
                "SELECT code FROM sl_dispositions WHERE pack_id = ?"
                " AND status = 'confirmed' LIMIT 1",
                (row["id"],),
            )
            if done is None:
                raise errors.ConflictError(
                    f"retired pack {code} has no confirmed disposition",
                    code="pack_no_disposition",
                )

    return guard


set_pack_status = entity.status_setter(
    PACK_STATUSES,
    table="sl_packs",
    label="retired pack",
    lookup=pack_row,
    transitions=PACK_TRANSITIONS,
    audit_action="slpack.status",
    entity="sl_pack",
    get_one=get_pack,
    guard_factory=_pack_guard,
)

# Grade assessments and modules live in secondlife_grades
# (split at the grading seam) and are re-exported here.
from solvara.secondlife_grades import (  # noqa: E402
    GRADE_STATUSES as GRADE_STATUSES,
)
from solvara.secondlife_grades import (  # noqa: E402
    GRADE_TRANSITIONS as GRADE_TRANSITIONS,
)
from solvara.secondlife_grades import (  # noqa: E402
    GRADES as GRADES,
)
from solvara.secondlife_grades import (  # noqa: E402
    MODULE_STATUSES as MODULE_STATUSES,
)
from solvara.secondlife_grades import (  # noqa: E402
    MODULE_TRANSITIONS as MODULE_TRANSITIONS,
)
from solvara.secondlife_grades import (  # noqa: E402
    add_grade as add_grade,
)
from solvara.secondlife_grades import (  # noqa: E402
    add_module as add_module,
)
from solvara.secondlife_grades import (  # noqa: E402
    get_grade as get_grade,
)
from solvara.secondlife_grades import (  # noqa: E402
    get_module as get_module,
)
from solvara.secondlife_grades import (  # noqa: E402
    grade_row as grade_row,
)
from solvara.secondlife_grades import (  # noqa: E402
    list_grades as list_grades,
)
from solvara.secondlife_grades import (  # noqa: E402
    list_modules as list_modules,
)
from solvara.secondlife_grades import (  # noqa: E402
    module_row as module_row,
)
from solvara.secondlife_grades import (  # noqa: E402
    present_module as present_module,
)
from solvara.secondlife_grades import (  # noqa: E402
    set_grade_status as set_grade_status,
)
from solvara.secondlife_grades import (  # noqa: E402
    set_module_status as set_module_status,
)

# Module tests live in secondlife_tests (split at the test seam)
# and are re-exported here for existing callers.
from solvara.secondlife_tests import (  # noqa: E402
    TEST_KINDS as TEST_KINDS,
)
from solvara.secondlife_tests import (  # noqa: E402
    TEST_STATUSES as TEST_STATUSES,
)
from solvara.secondlife_tests import (  # noqa: E402
    TEST_TRANSITIONS as TEST_TRANSITIONS,
)
from solvara.secondlife_tests import (  # noqa: E402
    add_test as add_test,
)
from solvara.secondlife_tests import (  # noqa: E402
    get_test as get_test,
)
from solvara.secondlife_tests import (  # noqa: E402
    list_tests as list_tests,
)
from solvara.secondlife_tests import (  # noqa: E402
    present_test as present_test,
)
from solvara.secondlife_tests import (  # noqa: E402
    set_test_status as set_test_status,
)
from solvara.secondlife_tests import (  # noqa: E402
    test_row as test_row,
)
