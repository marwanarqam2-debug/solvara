"""Cavern inspections: liner, rock mass, penstock and seepage.

An inspection records what was looked at, how, and what was found,
with the measured seepage and pressure on the day and the date
the next inspection falls due. The result must agree with the
measurement: a pass cannot carry seepage above the cavern limit,
a fail must bring the next inspection inside ninety days and a
conditional result inside a hundred and eighty, so a bad finding
cannot be parked for years. Pressure may not exceed the
hydrostatic pressure at cavern depth by more than a surge
allowance. One live inspection per cavern, kind and day, verified
second-person; only verified inspections clear the report.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, errors, validate
from solvara import phc_caverns as caverns
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative

INSPECTION_KINDS = ("liner", "rock_mass", "penstock", "gate_valve", "surge_shaft", "seepage")
INSPECTION_METHODS = ("visual", "sonar", "pressure_test", "rov", "diver", "geophysics")
INSPECTION_RESULTS = ("pass", "conditional", "fail")
INSPECTION_STATUSES = ("recorded", "verified", "void")
INSPECTION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
# A bad finding shortens the leash to the next look.
NEXT_DUE_LIMIT_DAYS = {"fail": 90, "conditional": 180}
# Surge allowance over hydrostatic pressure at depth, basis points.
SURGE_ALLOWANCE_BP = 12_500

_SELECT = (
    "SELECT phc_inspections.*, phc_caverns.code AS cavern_code,"
    " phc_caverns.status AS cavern_status,"
    " phc_caverns.depth_milli_m AS depth_milli_m,"
    " phc_caverns.seepage_limit_milli_m3_day AS seepage_limit_milli_m3_day,"
    " phc_caverns.commissioned_on AS cavern_commissioned_on"
    " FROM phc_inspections"
    " JOIN phc_caverns ON phc_caverns.id = phc_inspections.cavern_id"
)
_SPEC: entity.Spec = (
    "code",
    ("cavern", "cavern_code"),
    "kind",
    "method",
    "result",
    "inspected_on",
    "next_due_on",
    "seepage_milli_m3_day",
    entity.milli_field("seepage_m3_day", "seepage_milli_m3_day"),
    "pressure_kpa",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
inspection_row = entity.row_lookup(
    _SELECT, "phc_inspections", "cavern inspection", "phc_inspection_not_found"
)


def present_inspection(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["seepage_share_bp"] = ratio_bp(
        int(row["seepage_milli_m3_day"]), int(row["seepage_limit_milli_m3_day"])
    )
    presented["seepage_over_limit"] = int(row["seepage_milli_m3_day"]) > int(
        row["seepage_limit_milli_m3_day"]
    )
    presented["hydrostatic_kpa"] = half_up_div(int(row["depth_milli_m"]) * 981, 100_000)
    presented["interval_days"] = (
        parse_day(str(row["next_due_on"])) - parse_day(str(row["inspected_on"]))
    ).days
    return presented


get_inspection = entity.derived_presenter(inspection_row, present_inspection)
list_inspections = entity.presenting_lister(
    "list_inspections",
    _SELECT,
    _SPEC,
    "phc_inspections.inspected_on, phc_inspections.code",
    (
        ("cavern_code", "phc_caverns.code", validate.optional_code),
        (
            "status",
            "phc_inspections.status",
            validate.choice_filter(INSPECTION_STATUSES, "status"),
        ),
        ("kind", "phc_inspections.kind", validate.choice_filter(INSPECTION_KINDS, "kind")),
        (
            "result",
            "phc_inspections.result",
            validate.choice_filter(INSPECTION_RESULTS, "result"),
        ),
    ),
    get_inspection,
)


def add_inspection(
    store: Store,
    actor: str,
    *,
    code: str,
    cavern_code: str,
    kind: str,
    method: str,
    result: str,
    inspected_on: str,
    next_due_on: str,
    seepage_milli_m3_day: int,
    pressure_kpa: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, INSPECTION_KINDS, "kind")
    method = validate.require_choice(method, INSPECTION_METHODS, "method")
    result = validate.require_choice(result, INSPECTION_RESULTS, "result")
    inspected = parse_day(inspected_on, "inspected_on")
    next_due = parse_day(next_due_on, "next_due_on")
    if next_due <= inspected:
        raise errors.ValidationError(
            "next_due_on must fall after inspected_on", code="phc_next_due_not_after"
        )
    limit_days = NEXT_DUE_LIMIT_DAYS.get(result)
    if limit_days is not None and next_due > inspected + timedelta(days=limit_days):
        raise errors.ValidationError(
            f"a {result} result brings the next inspection inside {limit_days} days",
            code="phc_next_due_too_far",
        )
    require_non_negative(seepage_milli_m3_day, "seepage")
    require_non_negative(pressure_kpa, "pressure")
    note = validate.optional_text(note, "note")
    with store.transaction():
        cavern = caverns.require_live_cavern(store, cavern_code)
        if result == "pass" and seepage_milli_m3_day > int(cavern["seepage_limit_milli_m3_day"]):
            raise errors.ValidationError(
                "a pass cannot carry seepage above the cavern limit",
                code="phc_pass_above_seepage_limit",
            )
        hydrostatic = half_up_div(int(cavern["depth_milli_m"]) * 981, 100_000)
        if pressure_kpa * 10_000 > hydrostatic * SURGE_ALLOWANCE_BP:
            raise errors.ValidationError(
                "pressure exceeds hydrostatic pressure at depth plus surge allowance",
                code="phc_pressure_above_hydrostatic",
            )
        clash = store.fetch_one(
            "SELECT code FROM phc_inspections WHERE cavern_id = ?"
            " AND kind = ? AND inspected_on = ? AND status <> 'void'",
            (cavern["id"], kind, inspected.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"{kind} inspection {clash['code']} already covers {cavern_code}"
                f" on {inspected.isoformat()}",
                code="phc_inspection_duplicate_day",
            )
        return entity.create_row(
            store,
            actor,
            table="phc_inspections",
            label="cavern inspection",
            values={
                "code": code,
                "cavern_id": cavern["id"],
                "kind": kind,
                "method": method,
                "result": result,
                "inspected_on": inspected.isoformat(),
                "next_due_on": next_due.isoformat(),
                "seepage_milli_m3_day": seepage_milli_m3_day,
                "pressure_kpa": pressure_kpa,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="phcinsp.add",
            entity="phc_inspection",
            detail=f"{cavern_code} {kind} {result}",
            present_row=lambda s, c: get_inspection(s, c),
        )


_INSPECTION_DECISION = entity.DatedDecision(
    anchor_column="inspected_on",
    audit_action="phcinsp.status",
    before_code="phc_verified_before_inspection",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="phc_inspection",
    label="cavern inspection",
    message="cavern inspection {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="phc_inspections",
    transitions=INSPECTION_TRANSITIONS,
)


def set_inspection_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, INSPECTION_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=inspection_row,
        get_one=get_inspection,
        code=code,
        target=target,
        on=on,
        decision=_INSPECTION_DECISION,
    )
