"""Insulation checks on a thermal storage unit.

One row is one inspection of the shell and insulation layer --
thermography, surface survey, core sample or ultrasonic --
stating coverage of the shell, defects found, the hottest
surface spot and the insulation thickness measured. The
pass/fail decision is second-person and dated no earlier than
the check, and a pass is only available when the evidence
supports it: at least eighty percent coverage, at most two
defects, and no surface spot above eighty degrees. A failed
check stays on the register as evidence; the unit may not go
operating while its latest decided check is a failure, and
the report flags an operating unit in that state. One live
check per unit, day and method.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import gtes_units as units
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative

CHECK_METHODS = ("thermography", "surface_survey", "core_sample", "ultrasonic")
CHECK_STATUSES = ("recorded", "passed", "failed", "void")
CHECK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("passed", "failed", "void"),
    "passed": (),
    "failed": (),
    "void": (),
}
PASS_MIN_COVERAGE_BP = 8000
PASS_MAX_DEFECTS = 2
PASS_MAX_SURFACE_TEMP_C = 80

_SELECT = (
    "SELECT gtes_checks.*, gtes_units.code AS unit_code,"
    " gtes_units.status AS unit_status,"
    " sites.code AS site_code FROM gtes_checks"
    " JOIN gtes_units ON gtes_units.id = gtes_checks.unit_id"
    " JOIN sites ON sites.id = gtes_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "checked_on",
    "method",
    "coverage_bp",
    entity.bp_field("coverage_percent", "coverage_bp"),
    "defects_found",
    "max_surface_temp_c",
    "insulation_thickness_mm",
    "status",
    "created_by",
    "decided_by",
    "decided_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(
    _SELECT, "gtes_checks", "insulation check", "gtes_check_not_found"
)


def passable(row: Row) -> bool:
    """Whether the recorded evidence can support a pass."""
    return (
        int(row["coverage_bp"]) >= PASS_MIN_COVERAGE_BP
        and int(row["defects_found"]) <= PASS_MAX_DEFECTS
        and int(row["max_surface_temp_c"]) <= PASS_MAX_SURFACE_TEMP_C
    )


def present_check(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["passable"] = passable(row)
    presented["unit_status"] = row["unit_status"]
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "gtes_checks.checked_on, gtes_checks.code",
    (
        ("unit_code", "gtes_units.code", validate.optional_code),
        ("method", "gtes_checks.method", validate.choice_filter(CHECK_METHODS, "method")),
        ("status", "gtes_checks.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    checked_on: str,
    method: str,
    coverage_bp: int,
    defects_found: int,
    max_surface_temp_c: int,
    insulation_thickness_mm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, CHECK_METHODS, "method")
    checked_day = parse_day(checked_on, "checked_on").isoformat()
    if not 1000 <= coverage_bp <= 10_000:
        raise errors.ValidationError(
            "coverage must be between 10% and 100%", code="gtes_coverage_out_of_range"
        )
    require_non_negative(defects_found, "defects_found")
    if not 10 <= insulation_thickness_mm <= 2000:
        raise errors.ValidationError(
            "insulation thickness must be between 10 and 2000 mm",
            code="gtes_thickness_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_open_unit(store, unit_code)
        if checked_day < str(unit["starts_on"]):
            raise errors.ValidationError(
                f"checked_on {checked_day} precedes unit starts_on {unit['starts_on']}",
                code="gtes_check_before_unit_start",
            )
        if max_surface_temp_c > int(unit["hot_temp_c"]):
            raise errors.ValidationError(
                "hottest surface spot passes the hot envelope of the medium",
                code="gtes_surface_above_envelope",
            )
        clash = store.fetch_one(
            "SELECT code FROM gtes_checks WHERE unit_id = ?"
            " AND checked_on = ? AND method = ? AND status <> 'void'"
            " ORDER BY code LIMIT 1",
            (unit["id"], checked_day, method),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"check {clash['code']} already covers {unit_code}"
                f" by {method} on {checked_day}",
                code="gtes_check_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="gtes_checks",
            label="insulation check",
            values={
                "code": code,
                "unit_id": unit["id"],
                "checked_on": checked_day,
                "method": method,
                "coverage_bp": coverage_bp,
                "defects_found": defects_found,
                "max_surface_temp_c": max_surface_temp_c,
                "insulation_thickness_mm": insulation_thickness_mm,
                "status": "recorded",
                "decided_by": None,
                "decided_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="gtescheck.add",
            entity="gtes_check",
            detail=f"{unit_code} {method} {checked_day}",
            present_row=lambda s, c: get_check(s, c),
        )


def set_check_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CHECK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = check_row(store, code)
        entity.check_transition(
            "insulation check", code, str(row["status"]), target, CHECK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("passed", "failed"):
            entity.second_person(
                row, "created_by", actor, "insulation check", code, "recorded", "decide it"
            )
            if day < str(row["checked_on"]):
                raise errors.ValidationError(
                    f"decided_on {day} precedes checked_on {row['checked_on']}",
                    code="gtes_check_decided_before_check",
                )
            if target == "passed" and not passable(row):
                raise errors.ConflictError(
                    f"insulation check {code} cannot pass: coverage"
                    f" {row['coverage_bp']}bp, {row['defects_found']} defects,"
                    f" hottest spot {row['max_surface_temp_c']}C",
                    code="gtes_check_not_passable",
                )
            extra = {"decided_by": actor, "decided_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="gtes_checks",
            label="insulation check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="gtescheck.status",
            entity="gtes_check",
            extra=extra,
        )
        return get_check(store, code)
