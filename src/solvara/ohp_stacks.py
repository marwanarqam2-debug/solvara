"""Electrolyser stacks: one installed unit on one platform.

A stack is one electrolyser -- PEM, alkaline, solid-oxide or
anion-exchange -- installed on one offshore platform, with rated
power, cell count, nominal LHV efficiency and degradation rate.
The grade is derived, never typed: prime when efficiency and
degradation meet the tight band, standard when they meet the
looser band a platform may produce with while a replacement
ships, degraded otherwise. The pass/fail result is derived
against the platform's own efficiency promise, compared exactly,
so a standard stack on a platform that promised more still fails
here. Nominal efficiency may not claim more than the technology
credibly delivers, and one stack may not claim more than the
whole deck power. Approval is second-person, and a degraded or
failed stack may not be approved: it is rejected, not run.
Decommissioning needs no unverified run left open on the stack;
rejection needs no live run at all. One live stack reference per
platform.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ohp_platforms as platforms
from solvara.ohp_platforms import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

TECHNOLOGIES = ("pem", "alkaline", "soec", "aem")
STACK_STATUSES = ("received", "approved", "decommissioned", "rejected")
STACK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("approved", "rejected"),
    "approved": ("decommissioned", "rejected"),
    "decommissioned": (),
    "rejected": (),
}
RESULTS = ("pass", "fail")
GRADES = ("prime", "standard", "degraded")
# Grade bands: (min nominal efficiency bp LHV, max degradation
# bp per 1,000 hours). A fast-degrading stack is next season's
# outage whatever its nameplate says.
PRIME_BAND = (7_200, 30)
STANDARD_BAND = (6_500, 80)
# Highest nominal efficiency each technology credibly claims,
# bp LHV: solid-oxide runs hot and efficient, alkaline does not.
MAX_NOMINAL_EFFICIENCY_BP = {
    "pem": 8_000,
    "alkaline": 7_500,
    "soec": 9_000,
    "aem": 7_800,
}

_SELECT = (
    "SELECT ohp_stacks.*, ohp_platforms.code AS platform_code,"
    " ohp_platforms.min_efficiency_bp AS platform_min_efficiency,"
    " sites.code AS site_code"
    " FROM ohp_stacks"
    " JOIN ohp_platforms ON ohp_platforms.id = ohp_stacks.platform_id"
    " JOIN sites ON sites.id = ohp_platforms.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("platform", "platform_code"),
    ("site", "site_code"),
    "stack_ref",
    "technology",
    "status",
    "installed_on",
    "rated_power_mw_milli",
    "cell_count",
    "nominal_efficiency_bp",
    "degradation_bp_1000h",
    "grade",
    "result",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
stack_row = entity.row_lookup(_SELECT, "ohp_stacks", "electrolyser stack", "ohp_stack_not_found")


def stack_grade(nominal_efficiency_bp: int, degradation_bp_1000h: int) -> str:
    """Prime/standard/degraded from the measured stack evidence."""
    if nominal_efficiency_bp >= PRIME_BAND[0] and degradation_bp_1000h <= PRIME_BAND[1]:
        return "prime"
    if nominal_efficiency_bp >= STANDARD_BAND[0] and degradation_bp_1000h <= STANDARD_BAND[1]:
        return "standard"
    return "degraded"


def derive_result(nominal_efficiency_bp: int, min_efficiency_bp: int) -> str:
    """Pass/fail against the platform's efficiency promise, exactly."""
    return "pass" if nominal_efficiency_bp >= min_efficiency_bp else "fail"


def nominal_ceiling_bp(technology: str) -> int:
    """Highest nominal efficiency the technology credibly claims."""
    return MAX_NOMINAL_EFFICIENCY_BP[
        validate.require_choice(technology, TECHNOLOGIES, "technology")
    ]


def produced_kg_milli(store: Store, stack_id: object) -> int:
    """Hydrogen already produced on the stack by live runs."""
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(h2_produced_kg_milli), 0) AS produced"
            " FROM ohp_runs WHERE stack_id = ? AND status <> 'void'",
            (stack_id,),
        )
    )
    return int(row["produced"])


def present_stack(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ohp_runs"
            "   WHERE stack_id = ? AND status <> 'void') AS runs,"
            " (SELECT COUNT(*) FROM ohp_runs"
            "   WHERE stack_id = ? AND status = 'verified')"
            "   AS verified_runs,"
            " (SELECT COALESCE(SUM(energy_input_mwh_milli), 0)"
            "   FROM ohp_runs"
            "   WHERE stack_id = ? AND status = 'verified')"
            "   AS verified_energy_mwh_milli",
            (row["id"],) * 3,
        )
    )
    presented.update(
        entity.int_totals(totals, "runs", "verified_runs", "verified_energy_mwh_milli")
    )
    presented["produced_kg_milli"] = produced_kg_milli(store, row["id"])
    presented["passed"] = row["result"] == "pass"
    return presented


get_stack = entity.derived_presenter(stack_row, present_stack)
list_stacks = entity.presenting_lister(
    "list_stacks",
    _SELECT,
    _SPEC,
    "ohp_stacks.installed_on, ohp_stacks.code",
    (
        ("platform_code", "ohp_platforms.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "technology",
            "ohp_stacks.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
        ("grade", "ohp_stacks.grade", validate.choice_filter(GRADES, "grade")),
        ("result", "ohp_stacks.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "ohp_stacks.status",
            validate.choice_filter(STACK_STATUSES, "status"),
        ),
    ),
    get_stack,
)


def require_approved_stack(store: Store, code: str) -> Row:
    """Stack row for a run; only approved stacks produce."""
    row = stack_row(store, code)
    if row["status"] != "approved":
        raise errors.ConflictError(
            f"electrolyser stack {code} is {row['status']};"
            " a production run needs an approved stack",
            code="ohp_stack_not_approved",
        )
    return row


def add_stack(
    store: Store,
    actor: str,
    *,
    code: str,
    platform_code: str,
    stack_ref: str,
    technology: str,
    installed_on: str,
    rated_power_mw_milli: int,
    cell_count: int,
    nominal_efficiency_bp: int,
    degradation_bp_1000h: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    stack_ref = validate.require_code(stack_ref, "stack_ref")
    technology = validate.require_choice(technology, TECHNOLOGIES, "technology")
    installed = parse_day(installed_on, "installed_on").isoformat()
    require_range("rated_power_mw_milli", rated_power_mw_milli, 100, 2_000_000)
    require_range("cell_count", cell_count, 1, 100_000)
    require_range("nominal_efficiency_bp", nominal_efficiency_bp, 1_000, 10_000)
    require_range("degradation_bp_1000h", degradation_bp_1000h, 0, 10_000)
    ceiling = MAX_NOMINAL_EFFICIENCY_BP[technology]
    if nominal_efficiency_bp > ceiling:
        raise errors.ValidationError(
            f"nominal_efficiency_bp {nominal_efficiency_bp} exceeds the"
            f" {technology} ceiling {ceiling}",
            code="ohp_nominal_above_technology",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        platform = platforms.require_open_platform(store, platform_code)
        if installed < str(platform["commissioned_on"]):
            raise errors.ValidationError(
                f"installed_on {installed} precedes platform"
                f" {platform_code}'s commissioned_on {platform['commissioned_on']}",
                code="ohp_stack_before_platform",
            )
        if rated_power_mw_milli > int(platform["deck_power_mw_milli"]):
            raise errors.ValidationError(
                f"rated_power_mw_milli {rated_power_mw_milli} exceeds platform"
                f" {platform_code}'s deck power {platform['deck_power_mw_milli']}",
                code="ohp_stack_above_deck_power",
            )
        clash = store.fetch_one(
            "SELECT code FROM ohp_stacks WHERE platform_id = ?"
            " AND stack_ref = ? AND status <> 'rejected'",
            (platform["id"], stack_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"platform {platform_code} already has live stack"
                f" {clash['code']} for {stack_ref}",
                code="ohp_stack_duplicate_ref",
            )
        grade = stack_grade(nominal_efficiency_bp, degradation_bp_1000h)
        return entity.create_row(
            store,
            actor,
            table="ohp_stacks",
            label="electrolyser stack",
            values={
                "code": code,
                "platform_id": platform["id"],
                "stack_ref": stack_ref,
                "technology": technology,
                "status": "received",
                "installed_on": installed,
                "rated_power_mw_milli": rated_power_mw_milli,
                "cell_count": cell_count,
                "nominal_efficiency_bp": nominal_efficiency_bp,
                "degradation_bp_1000h": degradation_bp_1000h,
                "grade": grade,
                "result": derive_result(nominal_efficiency_bp, int(platform["min_efficiency_bp"])),
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "note": note,
            },
            audit_action="ohpstack.add",
            entity="ohp_stack",
            detail=f"{platform_code} {stack_ref} {grade}",
            present_row=lambda s, c: get_stack(s, c),
        )


def set_stack_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, STACK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = stack_row(store, code)
        entity.check_transition(
            "electrolyser stack", code, str(row["status"]), target, STACK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if day < str(row["installed_on"]):
            raise errors.ValidationError(
                f"status change on {day} precedes installed_on {row['installed_on']}",
                code="ohp_stack_status_before_installed",
            )
        entity.second_person(
            row, "created_by", actor, "electrolyser stack", code, "registered", "change it"
        )
        if target == "approved":
            if row["grade"] == "degraded" or row["result"] != "pass":
                raise errors.ConflictError(
                    f"electrolyser stack {code} is {row['grade']} / {row['result']};"
                    " it may not be approved for production",
                    code="ohp_stack_not_approvable",
                )
            extra = {"approved_by": actor, "approved_on": day}
        if target == "decommissioned":
            entity.require_no_blockers(
                store,
                row,
                "electrolyser stack",
                (
                    (
                        "SELECT code FROM ohp_runs"
                        " WHERE stack_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified production run",
                        "ohp_stack_runs_unverified",
                    ),
                ),
            )
        if target == "rejected" and produced_kg_milli(store, row["id"]) > 0:
            raise errors.ConflictError(
                f"electrolyser stack {code} has already produced hydrogen;"
                " it may not be rejected",
                code="ohp_stack_already_produced",
            )
        entity.apply_status_change(
            store,
            actor,
            table="ohp_stacks",
            label="electrolyser stack",
            row=row,
            target=target,
            transitions=STACK_TRANSITIONS,
            audit_action="ohpstack.status",
            entity="ohp_stack",
            extra=extra,
        )
        return get_stack(store, code)


def pass_share_bp(stacks: list[Payload]) -> int | None:
    """Share of listed stacks that passed, in bp."""
    passed = sum(1 for row in stacks if row["result"] == "pass")
    return ratio_bp(passed, len(stacks))
