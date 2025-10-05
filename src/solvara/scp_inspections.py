"""Canopy inspections: structure, drainage, lighting, corrosion.

An inspection records what was looked at, how, and what was
found, with the mid-span deflection and standing-water ponding
measured on the day and the date the next inspection falls due.
The result must agree with the measurement: a pass cannot carry
deflection beyond span/250 of the bay length it shelters or
ponding deep enough to load the roof, a fail must bring the next
inspection inside ninety days and a conditional result inside a
hundred and eighty, so a bad finding cannot be parked for years.
One live inspection per canopy, kind and day, verified second-
person; only verified inspections clear the report.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, errors, validate
from solvara import scp_canopies as canopies
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, require_non_negative

INSPECTION_KINDS = (
    "structure",
    "drainage",
    "lighting",
    "corrosion",
    "electrical",
    "snow_load",
)
INSPECTION_METHODS = (
    "visual",
    "torque_test",
    "thermal",
    "load_test",
    "ultrasonic",
    "drone",
)
INSPECTION_RESULTS = ("pass", "conditional", "fail")
INSPECTION_STATUSES = ("recorded", "verified", "void")
INSPECTION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
NEXT_DUE_LIMIT_DAYS = {"fail": 90, "conditional": 180}
# A pass may not pond water deeper than this on the roof, milli-m.
MAX_PASS_PONDING_MILLI_M = 25
# Deflection limit denominator: span/250, span taken as the
# canopy clearance-scaled bay length proxy stored per canopy.
DEFLECTION_SPAN_DIVISOR = 250

_SELECT = (
    "SELECT scp_inspections.*, scp_canopies.code AS canopy_code,"
    " scp_canopies.status AS canopy_status,"
    " scp_canopies.clearance_milli_m AS clearance_milli_m,"
    " scp_canopies.commissioned_on AS canopy_commissioned_on"
    " FROM scp_inspections"
    " JOIN scp_canopies ON scp_canopies.id = scp_inspections.canopy_id"
)
_SPEC: entity.Spec = (
    "code",
    ("canopy", "canopy_code"),
    "kind",
    "method",
    "result",
    "inspected_on",
    "next_due_on",
    "deflection_milli_mm",
    entity.milli_field("deflection_mm", "deflection_milli_mm"),
    "ponding_milli_m",
    entity.milli_field("ponding_m", "ponding_milli_m"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
inspection_row = entity.row_lookup(
    _SELECT, "scp_inspections", "canopy inspection", "scp_inspection_not_found"
)


def deflection_limit_milli_mm(clearance_milli_m: int) -> int:
    """Span/250 with span proxied by twice the clearance, in milli-mm."""
    return half_up_div(clearance_milli_m * 2 * 1000, DEFLECTION_SPAN_DIVISOR)


def present_inspection(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    limit = deflection_limit_milli_mm(int(row["clearance_milli_m"]))
    presented["deflection_limit_milli_mm"] = limit
    presented["deflection_over_limit"] = int(row["deflection_milli_mm"]) > limit
    presented["ponding_over_pass_limit"] = int(row["ponding_milli_m"]) > MAX_PASS_PONDING_MILLI_M
    presented["interval_days"] = (
        parse_day(str(row["next_due_on"])) - parse_day(str(row["inspected_on"]))
    ).days
    return presented


get_inspection = entity.derived_presenter(inspection_row, present_inspection)
list_inspections = entity.presenting_lister(
    "list_inspections",
    _SELECT,
    _SPEC,
    "scp_inspections.inspected_on, scp_inspections.code",
    (
        ("canopy_code", "scp_canopies.code", validate.optional_code),
        (
            "status",
            "scp_inspections.status",
            validate.choice_filter(INSPECTION_STATUSES, "status"),
        ),
        ("kind", "scp_inspections.kind", validate.choice_filter(INSPECTION_KINDS, "kind")),
        (
            "result",
            "scp_inspections.result",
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
    canopy_code: str,
    kind: str,
    method: str,
    result: str,
    inspected_on: str,
    next_due_on: str,
    deflection_milli_mm: int,
    ponding_milli_m: int,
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
            "next_due_on must fall after inspected_on", code="scp_next_due_not_after"
        )
    limit_days = NEXT_DUE_LIMIT_DAYS.get(result)
    if limit_days is not None and next_due > inspected + timedelta(days=limit_days):
        raise errors.ValidationError(
            f"a {result} result brings the next inspection inside {limit_days} days",
            code="scp_next_due_too_far",
        )
    require_non_negative(deflection_milli_mm, "deflection")
    require_non_negative(ponding_milli_m, "ponding")
    note = validate.optional_text(note, "note")
    with store.transaction():
        canopy = canopies.require_live_canopy(store, canopy_code)
        if result == "pass":
            if deflection_milli_mm > deflection_limit_milli_mm(int(canopy["clearance_milli_m"])):
                raise errors.ValidationError(
                    "a pass cannot carry deflection beyond span/250",
                    code="scp_pass_above_deflection_limit",
                )
            if ponding_milli_m > MAX_PASS_PONDING_MILLI_M:
                raise errors.ValidationError(
                    "a pass cannot carry ponding that loads the roof",
                    code="scp_pass_above_ponding_limit",
                )
        clash = store.fetch_one(
            "SELECT code FROM scp_inspections WHERE canopy_id = ?"
            " AND kind = ? AND inspected_on = ? AND status <> 'void'",
            (canopy["id"], kind, inspected.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"{kind} inspection {clash['code']} already covers {canopy_code}"
                f" on {inspected.isoformat()}",
                code="scp_inspection_duplicate_day",
            )
        return entity.create_row(
            store,
            actor,
            table="scp_inspections",
            label="canopy inspection",
            values={
                "code": code,
                "canopy_id": canopy["id"],
                "kind": kind,
                "method": method,
                "result": result,
                "inspected_on": inspected.isoformat(),
                "next_due_on": next_due.isoformat(),
                "deflection_milli_mm": deflection_milli_mm,
                "ponding_milli_m": ponding_milli_m,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="scpinsp.add",
            entity="scp_inspection",
            detail=f"{canopy_code} {kind} {result}",
            present_row=lambda s, c: get_inspection(s, c),
        )


_INSPECTION_DECISION = entity.DatedDecision(
    anchor_column="inspected_on",
    audit_action="scpinsp.status",
    before_code="scp_verified_before_inspection",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="scp_inspection",
    label="canopy inspection",
    message="canopy inspection {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="scp_inspections",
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
