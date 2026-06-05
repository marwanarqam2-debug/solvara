"""Wind turbine blade inspections.

Split from ``windrec_blades`` at the inspection seam: inspections
are drone, rope-access, platform, ground or internal; a drone
flight above its wind limit and a lone rope worker are refused
whole rather than recorded as if they happened, coverage is
never clamped, and verification is second-person. Re-exported
from ``windrec_blades`` so existing callers keep one import
surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.entity_decisions import second_person_dated_status
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

INSPECTION_METHODS = ("drone", "rope", "platform", "ground", "internal")
INSPECTION_STATUSES = entity.RECORDED_VERIFIED_STATUSES
INSPECTION_TRANSITIONS = entity.RECORDED_VERIFIED_LIFECYCLE
# Drone inspection wind limit: 15.0 m/s in tenths.
DRONE_WIND_LIMIT_TENTHS_MS = 150

_INSPECTION_SELECT = (
    "SELECT wr_inspections.*, wr_blades.code AS blade_code,"
    " assets.code AS asset_code FROM wr_inspections"
    " JOIN wr_blades ON wr_blades.id = wr_inspections.blade_id"
    " JOIN assets ON assets.id = wr_blades.asset_id"
)
_INSPECTION_SPEC: entity.Spec = (
    "code",
    ("blade", "blade_code"),
    ("asset", "asset_code"),
    "method",
    "inspected_on",
    "inspector",
    "coverage_bp",
    entity.bp_field("coverage_percent", "coverage_bp"),
    "findings_count",
    "wind_tenths_ms",
    entity.tenths_field("wind_ms", "wind_tenths_ms"),
    "crew_count",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
inspection_row = entity.row_lookup(_INSPECTION_SELECT, "wr_inspections", "blade inspection")
get_inspection = entity.presenter(inspection_row, _INSPECTION_SPEC)
list_inspections = entity.lister(
    "list_inspections",
    _INSPECTION_SELECT,
    _INSPECTION_SPEC,
    "wr_inspections.inspected_on, wr_inspections.code",
    (
        ("blade_code", "wr_blades.code", validate.optional_code),
        ("method", "wr_inspections.method", validate.choice_filter(INSPECTION_METHODS, "method")),
        (
            "status",
            "wr_inspections.status",
            validate.choice_filter(INSPECTION_STATUSES, "status"),
        ),
    ),
)


def add_inspection(
    store: Store,
    actor: str,
    *,
    code: str,
    blade_code: str,
    method: str,
    inspected_on: str,
    inspector: str,
    coverage_bp: int,
    findings_count: int,
    wind_tenths_ms: int,
    crew_count: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, INSPECTION_METHODS, "method")
    day = parse_day(inspected_on, "inspected_on").isoformat()
    inspector = validate.require_name(inspector, "inspector")
    if not 1 <= coverage_bp <= 10000:
        raise errors.ValidationError(
            "coverage must be between 0.01% and 100%",
            code="coverage_out_of_range",
        )
    require_non_negative(findings_count, "findings_count")
    require_non_negative(wind_tenths_ms, "wind")
    require_positive(crew_count, "crew_count")
    if method == "drone" and wind_tenths_ms > DRONE_WIND_LIMIT_TENTHS_MS:
        raise errors.ValidationError(
            "drone inspection wind exceeds the 15.0 m/s flight limit;"
            " the flight is refused, not recorded as flown",
            code="drone_wind_limit",
        )
    if method == "rope" and crew_count < 2:
        raise errors.ValidationError(
            "rope-access inspection needs a crew of at least 2",
            code="rope_crew_too_small",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        from solvara.windrec_blades import require_live_blade

        blade = require_live_blade(store, blade_code)
        if day < str(blade["installed_on"]):
            raise errors.ValidationError(
                f"inspected_on {day} precedes blade installation" f" {blade['installed_on']}",
                code="inspected_before_install",
            )
        clash = store.fetch_one(
            "SELECT code FROM wr_inspections WHERE blade_id = ?"
            " AND inspected_on = ? AND method = ? AND status != 'void'",
            (blade["id"], day, method),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"blade {blade_code} already has {method} inspection" f" {clash['code']} on {day}",
                code="inspection_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="wr_inspections",
            label="blade inspection",
            values={
                "code": code,
                "blade_id": blade["id"],
                "method": method,
                "inspected_on": day,
                "inspector": inspector,
                "coverage_bp": coverage_bp,
                "findings_count": findings_count,
                "wind_tenths_ms": wind_tenths_ms,
                "crew_count": crew_count,
                "status": "recorded",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="bladeinspect.add",
            entity="blade_inspection",
            detail=f"{method} on {blade_code} at {day}",
            lookup=inspection_row,
            spec=_INSPECTION_SPEC,
        )


_INSPECTION_DECISION = entity.DatedDecision(
    anchor_column="inspected_on",
    audit_action="bladeinspect.status",
    before_code="verified_before_inspected",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="blade_inspection",
    label="blade inspection",
    message="blade inspection {code} was recorded by {actor};" " a second person must verify it",
    on_column="verified_on",
    table="wr_inspections",
    transitions=INSPECTION_TRANSITIONS,
)


def set_inspection_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, INSPECTION_STATUSES, "status")
    # Validate the date shape even for void, like other dated decisions.
    day_or_today(on, "on")
    return second_person_dated_status(
        store,
        actor,
        lookup=inspection_row,
        get_one=get_inspection,
        code=code,
        target=target,
        on=on,
        decision=_INSPECTION_DECISION,
    )
