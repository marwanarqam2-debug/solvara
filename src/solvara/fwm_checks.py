"""Floating wind mooring integrity checks against their limits.

A mooring spread that corrodes, fatigues, abrades at the
fairlead, fouls with marine growth, drags its anchor or drifts
its tension sensors is a platform quietly leaving station, so
each finding is recorded against the limit it was judged by:
corrosion loss, fatigue life consumed, abrasion depth, growth
thickness, anchor drag distance and sensor drift each carry a
limit the measured figure must sit against. The result must
agree with the figures -- a pass above the limit or a fail below
it is refused, never stored -- the next due date must fall
within five years, so an integrity regime cannot defer itself
off the books, and verification is second-person, dated no
earlier than the check. A check may name one line or the whole
unit; a named line must belong to that unit and still be live.
One live unit-level check per kind per day, so a re-run
supersedes by voiding, not by duplicating.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, errors, validate
from solvara import fwm_lines as lines
from solvara import fwm_units as units
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

CHECK_KINDS = (
    "corrosion",
    "fatigue",
    "abrasion",
    "marine_growth",
    "anchor_drag",
    "tension_sensor",
)
CHECK_RESULTS = ("pass", "conditional", "fail")
CHECK_STATUSES = ("recorded", "verified", "void")
CHECK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
# Unit the milli figure counts, per kind.
CHECK_UNITS = {
    "corrosion": "mm loss",
    "fatigue": "% life consumed",
    "abrasion": "mm depth",
    "marine_growth": "mm thickness",
    "anchor_drag": "m drag",
    "tension_sensor": "% drift",
}
MAX_DUE_HORIZON_DAYS = 1826

_SELECT = (
    "SELECT fwm_checks.*, fwm_units.code AS unit_code,"
    " fwm_units.status AS unit_status,"
    " fwm_lines.code AS line_code,"
    " sites.code AS site_code FROM fwm_checks"
    " JOIN fwm_units ON fwm_units.id = fwm_checks.unit_id"
    " LEFT JOIN fwm_lines ON fwm_lines.id = fwm_checks.line_id"
    " JOIN sites ON sites.id = fwm_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("line", "line_code"),
    ("site", "site_code"),
    "kind",
    "limit_milli",
    entity.milli_field("limit", "limit_milli"),
    "measured_milli",
    entity.milli_field("measured", "measured_milli"),
    "result",
    "checked_on",
    "next_due_on",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(_SELECT, "fwm_checks", "mooring check", "fwm_check_not_found")


def present_check(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["unit_of_measure"] = CHECK_UNITS[str(row["kind"])]
    presented["headroom_milli"] = int(row["limit_milli"]) - int(row["measured_milli"])
    presented["measured_bp_of_limit"] = ratio_bp(
        int(row["measured_milli"]), int(row["limit_milli"])
    )
    presented["within_limit"] = int(row["measured_milli"]) <= int(row["limit_milli"])
    presented["due_horizon_days"] = (
        date.fromisoformat(str(row["next_due_on"])) - date.fromisoformat(str(row["checked_on"]))
    ).days
    presented["unit_status"] = row["unit_status"]
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "fwm_checks.checked_on, fwm_checks.code",
    (
        ("unit_code", "fwm_units.code", validate.optional_code),
        ("line_code", "fwm_lines.code", validate.optional_code),
        ("kind", "fwm_checks.kind", validate.choice_filter(CHECK_KINDS, "kind")),
        ("result", "fwm_checks.result", validate.choice_filter(CHECK_RESULTS, "result")),
        ("status", "fwm_checks.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    kind: str,
    limit_milli: int,
    measured_milli: int,
    result: str,
    checked_on: str,
    next_due_on: str,
    line_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CHECK_KINDS, "kind")
    result = validate.require_choice(result, CHECK_RESULTS, "result")
    require_positive(limit_milli, "limit")
    require_non_negative(measured_milli, "measured")
    if result == "pass" and measured_milli > limit_milli:
        raise errors.ValidationError(
            "a pass may not sit above its limit", code="fwm_check_pass_above_limit"
        )
    if result == "fail" and measured_milli <= limit_milli:
        raise errors.ValidationError(
            "a fail must sit above its limit", code="fwm_check_fail_within_limit"
        )
    checked_day = parse_day(checked_on, "checked_on")
    due_day = parse_day(next_due_on, "next_due_on")
    if due_day <= checked_day:
        raise errors.ValidationError(
            "next_due_on must fall after checked_on", code="fwm_check_due_not_after"
        )
    if (due_day - checked_day).days > MAX_DUE_HORIZON_DAYS:
        raise errors.ValidationError(
            "next_due_on may not defer the next check beyond five years",
            code="fwm_check_due_too_far",
        )
    checked = checked_day.isoformat()
    due = due_day.isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_open_unit(store, unit_code)
        line_id = None
        if line_code is not None:
            line = lines.line_row(store, line_code)
            if int(line["unit_id"]) != int(unit["id"]):
                raise errors.ConflictError(
                    f"line {line_code} does not belong to unit {unit_code}",
                    code="fwm_check_line_other_unit",
                )
            if line["status"] in ("retired", "void"):
                raise errors.ConflictError(
                    f"line {line_code} is {line['status']}",
                    code="fwm_check_line_closed",
                )
            line_id = line["id"]
        else:
            clash = store.fetch_one(
                "SELECT code FROM fwm_checks WHERE unit_id = ?"
                " AND kind = ? AND checked_on = ? AND status <> 'void'"
                " AND line_id IS NULL ORDER BY code LIMIT 1",
                (unit["id"], kind, checked),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"{kind} check {clash['code']} already covers" f" {unit_code} on {checked}",
                    code="fwm_check_duplicate_day",
                )
        return entity.create_row(
            store,
            actor,
            table="fwm_checks",
            label="mooring check",
            values={
                "code": code,
                "unit_id": unit["id"],
                "line_id": line_id,
                "kind": kind,
                "limit_milli": limit_milli,
                "measured_milli": measured_milli,
                "result": result,
                "checked_on": checked,
                "next_due_on": due,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="fwmcheck.add",
            entity="fwm_check",
            detail=f"{kind} {result} {measured_milli}/{limit_milli} at {unit_code}",
            present_row=lambda s, c: get_check(s, c),
        )


def set_check_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CHECK_STATUSES, "status")
    day = day_or_today(on, "verified_on")
    with store.transaction():
        row = check_row(store, code)
        entity.check_transition(
            "mooring check", code, str(row["status"]), target, CHECK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "mooring check",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["checked_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes checked_on {row['checked_on']}",
                    code="fwm_check_verified_before_checked",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="fwm_checks",
            label="mooring check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="fwmcheck.status",
            entity="fwm_check",
            extra=extra,
        )
        return get_check(store, code)
