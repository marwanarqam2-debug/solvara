"""Thermal rating checks: can the cable carry its load coolly?

A buried export cable that runs hot cooks its own insulation,
so each continuous, emergency or cyclic rating assessment is
recorded against the conductor temperature limit it was judged
by, with the load current and the assessed rating beside it.
The result must agree with the figures -- a pass above the
temperature limit or above the assessed rating, or a fail
inside both, is refused, never stored -- the assessed rating
may not claim beyond twice the circuit continuous rating, and
the next due date falls within five years so a rating regime
cannot defer itself off the books. One live check per circuit,
kind and day; verification is second-person. Temperature
headroom and load share of rating are derived.
"""

from __future__ import annotations

from datetime import date

from solvara import entity, errors, validate
from solvara import oss_circuits as circuits
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

CHECK_KINDS = ("continuous", "emergency", "cyclic")
CHECK_RESULTS = ("pass", "conditional", "fail")
CHECK_STATUSES = entity.RECORDED_VERIFIED_STATUSES
CHECK_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
MIN_TEMP_TENTHS_C = -500
MAX_TEMP_TENTHS_C = 2_500
MAX_ASSESSED_MULTIPLE = 2
MAX_DUE_HORIZON_DAYS = 1826

_SELECT = (
    "SELECT oss_checks.*, oss_circuits.code AS circuit_code,"
    " oss_circuits.status AS circuit_status,"
    " oss_circuits.continuous_milli_a AS circuit_continuous_milli_a,"
    " oss_substations.code AS substation_code,"
    " sites.code AS site_code FROM oss_checks"
    " JOIN oss_circuits ON oss_circuits.id = oss_checks.circuit_id"
    " JOIN oss_substations"
    " ON oss_substations.id = oss_circuits.substation_id"
    " JOIN sites ON sites.id = oss_substations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("circuit", "circuit_code"),
    ("substation", "substation_code"),
    ("site", "site_code"),
    "kind",
    "limit_temp_tenths_c",
    entity.tenths_field("limit_temp_c", "limit_temp_tenths_c"),
    "measured_temp_tenths_c",
    entity.tenths_field("measured_temp_c", "measured_temp_tenths_c"),
    "load_milli_a",
    entity.milli_field("load_a", "load_milli_a"),
    "assessed_milli_a",
    entity.milli_field("assessed_a", "assessed_milli_a"),
    "result",
    "checked_on",
    "next_due_on",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(_SELECT, "oss_checks", "thermal check", "oss_check_not_found")


def present_check(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["temp_headroom_tenths_c"] = int(row["limit_temp_tenths_c"]) - int(
        row["measured_temp_tenths_c"]
    )
    presented["load_bp_of_assessed"] = ratio_bp(
        int(row["load_milli_a"]), int(row["assessed_milli_a"])
    )
    presented["assessed_bp_of_continuous"] = ratio_bp(
        int(row["assessed_milli_a"]), int(row["circuit_continuous_milli_a"])
    )
    presented["within_limits"] = int(row["measured_temp_tenths_c"]) <= int(
        row["limit_temp_tenths_c"]
    ) and int(row["load_milli_a"]) <= int(row["assessed_milli_a"])
    presented["due_horizon_days"] = (
        date.fromisoformat(str(row["next_due_on"])) - date.fromisoformat(str(row["checked_on"]))
    ).days
    presented["circuit_status"] = row["circuit_status"]
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "oss_checks.checked_on, oss_checks.code",
    (
        ("circuit_code", "oss_circuits.code", validate.optional_code),
        ("kind", "oss_checks.kind", validate.choice_filter(CHECK_KINDS, "kind")),
        ("result", "oss_checks.result", validate.choice_filter(CHECK_RESULTS, "result")),
        ("status", "oss_checks.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    circuit_code: str,
    kind: str,
    limit_temp_tenths_c: int,
    measured_temp_tenths_c: int,
    load_milli_a: int,
    assessed_milli_a: int,
    result: str,
    checked_on: str,
    next_due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, CHECK_KINDS, "kind")
    result = validate.require_choice(result, CHECK_RESULTS, "result")
    for value, field in (
        (limit_temp_tenths_c, "limit_temp"),
        (measured_temp_tenths_c, "measured_temp"),
    ):
        if not MIN_TEMP_TENTHS_C <= value <= MAX_TEMP_TENTHS_C:
            raise errors.ValidationError(
                f"{field} must be between -50 and 250 C",
                code="oss_check_temp_out_of_range",
            )
    require_non_negative(load_milli_a, "load")
    require_positive(assessed_milli_a, "assessed")
    over_temp = measured_temp_tenths_c > limit_temp_tenths_c
    over_load = load_milli_a > assessed_milli_a
    if result == "pass" and (over_temp or over_load):
        raise errors.ValidationError(
            "a pass may not sit above its temperature limit or rating",
            code="oss_check_pass_above_limit",
        )
    if result == "fail" and not (over_temp or over_load):
        raise errors.ValidationError(
            "a fail must sit above its temperature limit or rating",
            code="oss_check_fail_within_limit",
        )
    checked_day = parse_day(checked_on, "checked_on")
    due_day = parse_day(next_due_on, "next_due_on")
    if due_day <= checked_day:
        raise errors.ValidationError(
            "next_due_on must fall after checked_on", code="oss_check_due_not_after"
        )
    if (due_day - checked_day).days > MAX_DUE_HORIZON_DAYS:
        raise errors.ValidationError(
            "next_due_on may not defer the next check beyond five years",
            code="oss_check_due_too_far",
        )
    checked = checked_day.isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        circuit = circuits.require_live_circuit(store, circuit_code)
        if assessed_milli_a > int(circuit["continuous_milli_a"]) * MAX_ASSESSED_MULTIPLE:
            raise errors.ConflictError(
                f"assessed rating {assessed_milli_a} milli-A claims beyond"
                f" twice continuous rating {circuit['continuous_milli_a']}"
                f" milli-A on {circuit_code}",
                code="oss_check_assessed_too_high",
            )
        clash = store.fetch_one(
            "SELECT code FROM oss_checks WHERE circuit_id = ?"
            " AND kind = ? AND checked_on = ? AND status <> 'void'"
            " ORDER BY code LIMIT 1",
            (circuit["id"], kind, checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"{kind} check {clash['code']} already covers" f" {circuit_code} on {checked}",
                code="oss_check_duplicate_day",
            )
        return entity.create_row(
            store,
            actor,
            table="oss_checks",
            label="thermal check",
            values={
                "code": code,
                "circuit_id": circuit["id"],
                "kind": kind,
                "limit_temp_tenths_c": limit_temp_tenths_c,
                "measured_temp_tenths_c": measured_temp_tenths_c,
                "load_milli_a": load_milli_a,
                "assessed_milli_a": assessed_milli_a,
                "result": result,
                "checked_on": checked,
                "next_due_on": due_day.isoformat(),
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="osscheck.add",
            entity="oss_check",
            detail=f"{kind} {result} load {load_milli_a}/{assessed_milli_a} at {circuit_code}",
            present_row=lambda s, c: get_check(s, c),
        )


_VERIFIED_DECISION = entity.DatedDecision(
    anchor_column="checked_on",
    audit_action="osscheck.status",
    before_code="oss_check_verified_before_checked",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="oss_check",
    label="thermal check",
    message="thermal check {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="oss_checks",
    transitions=CHECK_TRANSITIONS,
)
set_check_status = dated_status_setter(
    CHECK_STATUSES, lookup=check_row, get_one=get_check, decision=_VERIFIED_DECISION
)
