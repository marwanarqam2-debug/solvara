"""Solar thermal district safety checks against their limits.

A collector field that stagnates, freezes, loses glycol
strength, over-pressures, leaks or sheds insulation heat is a
district scheme quietly failing, so each finding is recorded
against the limit it was judged by: stagnation temperature,
freeze-protection margin, glycol concentration, loop pressure,
leakage rate and insulation loss each carry a limit the
measured figure must sit against. The result must agree with
the figures -- a pass above the limit or a fail below it is
refused, never stored -- and verification is second-person,
dated no earlier than the check. A check may name one
collector array or the whole plant; a named collector must
belong to that plant. One live plant-level check per kind per
day, so a re-run supersedes by voiding, not by duplicating.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import sdt_collectors as collectors
from solvara import sdt_plants as plants
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

CHECK_KINDS = (
    "stagnation",
    "freeze_protection",
    "glycol",
    "pressure",
    "leakage",
    "insulation",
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
    "stagnation": "degC",
    "freeze_protection": "degC margin",
    "glycol": "% concentration",
    "pressure": "bar",
    "leakage": "L/day",
    "insulation": "W/m",
}

_SELECT = (
    "SELECT sdt_checks.*, sdt_plants.code AS plant_code,"
    " sdt_plants.status AS plant_status,"
    " sdt_collectors.code AS collector_code,"
    " sites.code AS site_code FROM sdt_checks"
    " JOIN sdt_plants ON sdt_plants.id = sdt_checks.plant_id"
    " LEFT JOIN sdt_collectors ON sdt_collectors.id = sdt_checks.collector_id"
    " JOIN sites ON sites.id = sdt_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("collector", "collector_code"),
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
check_row = entity.row_lookup(_SELECT, "sdt_checks", "solar thermal check", "sdt_check_not_found")


def present_check(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["unit"] = CHECK_UNITS[str(row["kind"])]
    presented["headroom_milli"] = int(row["limit_milli"]) - int(row["measured_milli"])
    presented["measured_bp_of_limit"] = ratio_bp(
        int(row["measured_milli"]), int(row["limit_milli"])
    )
    presented["within_limit"] = int(row["measured_milli"]) <= int(row["limit_milli"])
    presented["plant_status"] = row["plant_status"]
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "sdt_checks.checked_on, sdt_checks.code",
    (
        ("plant_code", "sdt_plants.code", validate.optional_code),
        ("collector_code", "sdt_collectors.code", validate.optional_code),
        ("kind", "sdt_checks.kind", validate.choice_filter(CHECK_KINDS, "kind")),
        ("result", "sdt_checks.result", validate.choice_filter(CHECK_RESULTS, "result")),
        ("status", "sdt_checks.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    kind: str,
    limit_milli: int,
    measured_milli: int,
    result: str,
    checked_on: str,
    next_due_on: str,
    collector_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CHECK_KINDS, "kind")
    result = validate.require_choice(result, CHECK_RESULTS, "result")
    require_positive(limit_milli, "limit")
    require_non_negative(measured_milli, "measured")
    if result == "pass" and measured_milli > limit_milli:
        raise errors.ValidationError(
            "a pass may not sit above its limit", code="sdt_check_pass_above_limit"
        )
    if result == "fail" and measured_milli <= limit_milli:
        raise errors.ValidationError(
            "a fail must sit above its limit", code="sdt_check_fail_within_limit"
        )
    checked = parse_day(checked_on, "checked_on").isoformat()
    due = parse_day(next_due_on, "next_due_on").isoformat()
    if due <= checked:
        raise errors.ValidationError(
            "next_due_on must fall after checked_on", code="sdt_check_due_not_after"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_open_plant(store, plant_code)
        collector_id = None
        if collector_code is not None:
            collector = collectors.collector_row(store, collector_code)
            if int(collector["plant_id"]) != int(plant["id"]):
                raise errors.ConflictError(
                    f"collector {collector_code} does not belong to plant {plant_code}",
                    code="sdt_check_collector_other_plant",
                )
            if collector["status"] in ("retired", "void"):
                raise errors.ConflictError(
                    f"collector {collector_code} is {collector['status']}",
                    code="sdt_check_collector_closed",
                )
            collector_id = collector["id"]
        else:
            clash = store.fetch_one(
                "SELECT code FROM sdt_checks WHERE plant_id = ?"
                " AND kind = ? AND checked_on = ? AND status <> 'void'"
                " AND collector_id IS NULL ORDER BY code LIMIT 1",
                (plant["id"], kind, checked),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"{kind} check {clash['code']} already covers"
                    f" {plant_code} on {checked}",
                    code="sdt_check_duplicate_day",
                )
        return entity.create_row(
            store,
            actor,
            table="sdt_checks",
            label="solar thermal check",
            values={
                "code": code,
                "plant_id": plant["id"],
                "collector_id": collector_id,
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
            audit_action="sdtcheck.add",
            entity="sdt_check",
            detail=f"{kind} {result} {measured_milli}/{limit_milli} at {plant_code}",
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
            "solar thermal check", code, str(row["status"]), target, CHECK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "solar thermal check",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["checked_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes checked_on {row['checked_on']}",
                    code="sdt_check_verified_before_checked",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="sdt_checks",
            label="solar thermal check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="sdtcheck.status",
            entity="sdt_check",
            extra=extra,
        )
        return get_check(store, code)
