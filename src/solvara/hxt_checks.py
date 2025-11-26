"""Export terminal safety checks against their limits.

A terminal that ships off-spec purity, boils off beyond its
limit, or loads through a worn arm, slack moorings, dead gas
detectors or failed insulation is an incident being scheduled,
so each finding is recorded against the limit it was judged
by. The result must agree with the figures -- a pass above
the limit or a fail below it is refused, never stored -- and
verification is second-person, dated no earlier than the
check. A check may name one tank or the whole terminal; a
named tank must belong to that terminal and still be live.
One live terminal-level check per kind per day, so a re-run
supersedes by voiding, not by duplicating.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import hxt_tanks as tanks
from solvara import hxt_terminals as terminals
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

CHECK_KINDS = (
    "purity",
    "boiloff",
    "loading_arm",
    "mooring",
    "gas_detection",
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
    "purity": "ppm impurity",
    "boiloff": "%/day",
    "loading_arm": "mm wear",
    "mooring": "kN line load",
    "gas_detection": "s response",
    "insulation": "W/m2 heat leak",
}

_SELECT = (
    "SELECT hxt_checks.*, hxt_terminals.code AS terminal_code,"
    " hxt_terminals.status AS terminal_status,"
    " hxt_tanks.code AS tank_code,"
    " sites.code AS site_code FROM hxt_checks"
    " JOIN hxt_terminals ON hxt_terminals.id = hxt_checks.terminal_id"
    " LEFT JOIN hxt_tanks ON hxt_tanks.id = hxt_checks.tank_id"
    " JOIN sites ON sites.id = hxt_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("terminal", "terminal_code"),
    ("tank", "tank_code"),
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
check_row = entity.row_lookup(_SELECT, "hxt_checks", "hydrogen export check", "hxt_check_not_found")


def present_check(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["unit"] = CHECK_UNITS[str(row["kind"])]
    presented["headroom_milli"] = int(row["limit_milli"]) - int(row["measured_milli"])
    presented["measured_bp_of_limit"] = ratio_bp(
        int(row["measured_milli"]), int(row["limit_milli"])
    )
    presented["within_limit"] = int(row["measured_milli"]) <= int(row["limit_milli"])
    presented["terminal_status"] = row["terminal_status"]
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "hxt_checks.checked_on, hxt_checks.code",
    (
        ("terminal_code", "hxt_terminals.code", validate.optional_code),
        ("tank_code", "hxt_tanks.code", validate.optional_code),
        ("kind", "hxt_checks.kind", validate.choice_filter(CHECK_KINDS, "kind")),
        ("result", "hxt_checks.result", validate.choice_filter(CHECK_RESULTS, "result")),
        ("status", "hxt_checks.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    terminal_code: str,
    kind: str,
    limit_milli: int,
    measured_milli: int,
    result: str,
    checked_on: str,
    next_due_on: str,
    tank_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CHECK_KINDS, "kind")
    result = validate.require_choice(result, CHECK_RESULTS, "result")
    require_positive(limit_milli, "limit")
    require_non_negative(measured_milli, "measured")
    if result == "pass" and measured_milli > limit_milli:
        raise errors.ValidationError(
            "a pass may not sit above its limit", code="hxt_check_pass_above_limit"
        )
    if result == "fail" and measured_milli <= limit_milli:
        raise errors.ValidationError(
            "a fail must sit above its limit", code="hxt_check_fail_within_limit"
        )
    checked = parse_day(checked_on, "checked_on").isoformat()
    due = parse_day(next_due_on, "next_due_on").isoformat()
    if due <= checked:
        raise errors.ValidationError(
            "next_due_on must fall after checked_on", code="hxt_check_due_not_after"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        terminal = terminals.require_open_terminal(store, terminal_code)
        tank_id = None
        if tank_code is not None:
            tank = tanks.tank_row(store, tank_code)
            if int(tank["terminal_id"]) != int(terminal["id"]):
                raise errors.ConflictError(
                    f"tank {tank_code} does not belong to terminal {terminal_code}",
                    code="hxt_check_tank_other_terminal",
                )
            if tank["status"] in ("retired", "void"):
                raise errors.ConflictError(
                    f"tank {tank_code} is {tank['status']}",
                    code="hxt_check_tank_closed",
                )
            tank_id = tank["id"]
        else:
            clash = store.fetch_one(
                "SELECT code FROM hxt_checks WHERE terminal_id = ?"
                " AND kind = ? AND checked_on = ? AND status <> 'void'"
                " AND tank_id IS NULL ORDER BY code LIMIT 1",
                (terminal["id"], kind, checked),
            )
            if clash is not None:
                raise errors.ConflictError(
                    f"{kind} check {clash['code']} already covers" f" {terminal_code} on {checked}",
                    code="hxt_check_duplicate_day",
                )
        return entity.create_row(
            store,
            actor,
            table="hxt_checks",
            label="hydrogen export check",
            values={
                "code": code,
                "terminal_id": terminal["id"],
                "tank_id": tank_id,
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
            audit_action="hxtcheck.add",
            entity="hxt_check",
            detail=f"{kind} {result} {measured_milli}/{limit_milli} at {terminal_code}",
            present_row=lambda s, c: get_check(s, c),
        )


_CHECK_DECISION = entity.DatedDecision(
    anchor_column="checked_on",
    audit_action="hxtcheck.status",
    before_code="hxt_check_verified_before_checked",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="hxt_check",
    label="hydrogen export check",
    message="hydrogen export check {code} was recorded by {actor};"
    " a second person must verify it",
    on_column="verified_on",
    table="hxt_checks",
    transitions=CHECK_TRANSITIONS,
)
set_check_status = dated_status_setter(
    CHECK_STATUSES, lookup=check_row, get_one=get_check, decision=_CHECK_DECISION
)
