"""Emissions checks: what actually left the stack.

A check is one stack measurement on one kiln line: stack
temperature, oxygen, flow, and the five pollutants cement
kilns are permitted on -- nitrogen oxides, sulphur dioxide,
dust, carbon monoxide and mercury. A clean / watch / breach
health grade is derived from the permit-style limits (watch at
80% of a limit, breach above it), never typed, and the result
fails exactly on breach. Oxygen above ambient means the sample
was diluted or the probe leaked, so it is refused rather than
graded. One live check per line per day. Verification is
second-person; a recorded check may be voided, a verified one
is the record. The line report treats watch as a concern and
breach as a failure, so a line drifting toward its limits is
visible before it crosses them.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import gck_lines as lines
from solvara.entity_setters import verified_status_setter
from solvara.gck_lines import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp

CHECK_STATUSES = ("recorded", "verified", "void")
CHECK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
HEALTHS = ("clean", "watch", "breach")
# Permit-style limits: NOx 200, SO2 50, dust 10, CO 200 mg/m3
# and mercury 50 ug/m3, in the stored milli-units.
LIMITS = {
    "nox_milli_mg_m3": 200_000,
    "so2_milli_mg_m3": 50_000,
    "dust_milli_mg_m3": 10_000,
    "co_milli_mg_m3": 200_000,
    "mercury_milli_ug_m3": 50_000,
}
WATCH_BP = 8_000
MAX_OXYGEN_BP = 2_100

_SELECT = (
    "SELECT gck_emissions_checks.*, gck_kiln_lines.code AS line_code,"
    " sites.code AS site_code"
    " FROM gck_emissions_checks"
    " JOIN gck_kiln_lines ON gck_kiln_lines.id = gck_emissions_checks.line_id"
    " JOIN sites ON sites.id = gck_kiln_lines.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    ("site", "site_code"),
    "status",
    "checked_on",
    "stack_temp_milli_c",
    entity.milli_field("stack_temp_c", "stack_temp_milli_c"),
    "oxygen_bp",
    entity.bp_field("oxygen_percent", "oxygen_bp"),
    "flow_milli_m3_s",
    "nox_milli_mg_m3",
    "so2_milli_mg_m3",
    "dust_milli_mg_m3",
    "co_milli_mg_m3",
    "mercury_milli_ug_m3",
    "health",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(
    _SELECT, "gck_emissions_checks", "emissions check", "gck_check_not_found"
)


def worst_limit_bp(measurements: dict[str, int]) -> int:
    """Highest pollutant as a share of its limit, in bp."""
    return max(ratio_bp(measurements[field], limit) or 0 for field, limit in LIMITS.items())


def derive_health(measurements: dict[str, int]) -> str:
    """Clean/watch/breach from the worst limit share, exact."""
    if any(measurements[field] > limit for field, limit in LIMITS.items()):
        return "breach"
    if any(measurements[field] * 10_000 >= WATCH_BP * limit for field, limit in LIMITS.items()):
        return "watch"
    return "clean"


def derive_result(health: str) -> str:
    """Pass/fail from health: breach fails, watch passes."""
    return "fail" if health == "breach" else "pass"


def present_check(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["worst_limit_bp"] = worst_limit_bp({field: int(row[field]) for field in LIMITS})
    presented["passed"] = row["result"] == "pass"
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "gck_emissions_checks.checked_on, gck_emissions_checks.code",
    (
        ("line_code", "gck_kiln_lines.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "health",
            "gck_emissions_checks.health",
            validate.choice_filter(HEALTHS, "health"),
        ),
        (
            "result",
            "gck_emissions_checks.result",
            validate.choice_filter(RESULTS, "result"),
        ),
        (
            "status",
            "gck_emissions_checks.status",
            validate.choice_filter(CHECK_STATUSES, "status"),
        ),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    checked_on: str,
    stack_temp_milli_c: int,
    oxygen_bp: int,
    flow_milli_m3_s: int,
    nox_milli_mg_m3: int,
    so2_milli_mg_m3: int,
    dust_milli_mg_m3: int,
    co_milli_mg_m3: int,
    mercury_milli_ug_m3: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    checked = parse_day(checked_on, "checked_on").isoformat()
    require_range("stack_temp_milli_c", stack_temp_milli_c, 0, 600_000)
    require_range("oxygen_bp", oxygen_bp, 0, MAX_OXYGEN_BP)
    require_range("flow_milli_m3_s", flow_milli_m3_s, 1, 1_000_000_000)
    require_range("nox_milli_mg_m3", nox_milli_mg_m3, 0, 10_000_000)
    require_range("so2_milli_mg_m3", so2_milli_mg_m3, 0, 10_000_000)
    require_range("dust_milli_mg_m3", dust_milli_mg_m3, 0, 10_000_000)
    require_range("co_milli_mg_m3", co_milli_mg_m3, 0, 100_000_000)
    require_range("mercury_milli_ug_m3", mercury_milli_ug_m3, 0, 1_000_000)
    measurements = {
        "nox_milli_mg_m3": nox_milli_mg_m3,
        "so2_milli_mg_m3": so2_milli_mg_m3,
        "dust_milli_mg_m3": dust_milli_mg_m3,
        "co_milli_mg_m3": co_milli_mg_m3,
        "mercury_milli_ug_m3": mercury_milli_ug_m3,
    }
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = lines.require_open_line(store, line_code)
        if checked < str(line["commissioned_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes line {line_code}'s"
                f" commissioned_on {line['commissioned_on']}",
                code="gck_check_before_line",
            )
        clash = store.fetch_one(
            "SELECT code FROM gck_emissions_checks WHERE line_id = ?"
            " AND checked_on = ? AND status <> 'void'",
            (line["id"], checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"line {line_code} already has live emissions check"
                f" {clash['code']} on {checked}",
                code="gck_check_duplicate_day",
            )
        health = derive_health(measurements)
        return entity.create_row(
            store,
            actor,
            table="gck_emissions_checks",
            label="emissions check",
            values={
                "code": code,
                "line_id": line["id"],
                "status": "recorded",
                "checked_on": checked,
                "stack_temp_milli_c": stack_temp_milli_c,
                "oxygen_bp": oxygen_bp,
                "flow_milli_m3_s": flow_milli_m3_s,
                **measurements,
                "health": health,
                "result": derive_result(health),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="gckcheck.add",
            entity="gck_emissions_check",
            detail=f"{line_code} {health} {checked}",
            present_row=lambda s, c: get_check(s, c),
        )


set_check_status = verified_status_setter(
    CHECK_STATUSES,
    lookup=check_row,
    get_one=get_check,
    transitions=CHECK_TRANSITIONS,
    table="gck_emissions_checks",
    label="emissions check",
    entity="gck_emissions_check",
    audit_action="gckcheck.status",
    anchor_column="checked_on",
    before_code="gck_check_verified_before_checked",
)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed checks that passed, in bp."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
