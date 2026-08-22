"""Safety checks: the evidence a terminal may load at all.

A check is one dated inspection of one terminal's ammonia
safety: gas-detector coverage over the jetty and sphere
farm, the peak ammonia concentration measured, relief-valve
test coverage and exclusion-zone breaches. Health is
derived, never typed: sound when every measure sits inside
the sound band, stop when any measure breaches the stop
band (a blind detector array misses a toxic leak, a high
peak reading is the leak already happening, an untested
relief valve turns overpressure into a sphere failure, and
people inside the exclusion zone are the exposed), watch
between. The bands tighten for marine-arm terminals, which
load fastest with the largest inventory in motion. A stop
check fails; sound and watch pass, with watch carried into
the terminal report as a concern until fresher evidence
replaces it. One live check per terminal per day.
Verification is second-person; a recorded check may be
voided, a verified one is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import nh3_terminals as terminals
from solvara.nh3_terminals import require_range
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

CHECK_STATUSES = ("recorded", "verified", "void")
CHECK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
RESULTS = ("pass", "fail")
HEALTHS = ("sound", "watch", "stop")
# Bands per mode: (min detector coverage bp, max peak NH3
# ppm, min relief coverage bp, max exclusion breaches).
SOUND_BAND = {
    "marine_arm": (9_900, 25, 9_900, 0),
    "flexible_hose": (9_800, 25, 9_800, 0),
}
STOP_BAND = {
    "marine_arm": (9_000, 300, 9_000, 2),
    "flexible_hose": (8_500, 300, 8_500, 3),
}

_SELECT = (
    "SELECT nh3_checks.*, nh3_terminals.code AS terminal_code,"
    " nh3_terminals.transfer_mode AS transfer_mode,"
    " sites.code AS site_code"
    " FROM nh3_checks"
    " JOIN nh3_terminals ON nh3_terminals.id = nh3_checks.terminal_id"
    " JOIN sites ON sites.id = nh3_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("terminal", "terminal_code"),
    ("site", "site_code"),
    "transfer_mode",
    "status",
    "checked_on",
    "detector_coverage_bp",
    "max_nh3_ppm",
    "relief_coverage_bp",
    "exclusion_breaches",
    "health",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(_SELECT, "nh3_checks", "safety check", "nh3_check_not_found")


def check_health(
    transfer_mode: str,
    detector_coverage_bp: int,
    max_nh3_ppm: int,
    relief_coverage_bp: int,
    exclusion_breaches: int,
) -> str:
    """Sound/watch/stop from the measured terminal evidence."""
    mode = validate.require_choice(transfer_mode, terminals.TRANSFER_MODES, "transfer_mode")
    stop_det, stop_ppm, stop_relief, stop_breach = STOP_BAND[mode]
    if (
        detector_coverage_bp < stop_det
        or max_nh3_ppm > stop_ppm
        or relief_coverage_bp < stop_relief
        or exclusion_breaches > stop_breach
    ):
        return "stop"
    sound_det, sound_ppm, sound_relief, sound_breach = SOUND_BAND[mode]
    if (
        detector_coverage_bp >= sound_det
        and max_nh3_ppm <= sound_ppm
        and relief_coverage_bp >= sound_relief
        and exclusion_breaches <= sound_breach
    ):
        return "sound"
    return "watch"


def derive_result(health: str) -> str:
    """A stop check fails; sound and watch pass."""
    return "fail" if health == "stop" else "pass"


def present_check(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["passed"] = row["result"] == "pass"
    return presented


get_check = entity.derived_presenter(check_row, present_check)
list_checks = entity.presenting_lister(
    "list_checks",
    _SELECT,
    _SPEC,
    "nh3_checks.checked_on, nh3_checks.code",
    (
        ("terminal_code", "nh3_terminals.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("health", "nh3_checks.health", validate.choice_filter(HEALTHS, "health")),
        ("result", "nh3_checks.result", validate.choice_filter(RESULTS, "result")),
        ("status", "nh3_checks.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    terminal_code: str,
    checked_on: str,
    detector_coverage_bp: int,
    max_nh3_ppm: int,
    relief_coverage_bp: int,
    exclusion_breaches: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    checked = parse_day(checked_on, "checked_on").isoformat()
    require_range("detector_coverage_bp", detector_coverage_bp, 0, 10_000)
    require_range("max_nh3_ppm", max_nh3_ppm, 0, 1_000)
    require_range("relief_coverage_bp", relief_coverage_bp, 0, 10_000)
    require_range("exclusion_breaches", exclusion_breaches, 0, 100)
    note = validate.optional_text(note, "note")
    with store.transaction():
        terminal = terminals.require_open_terminal(store, terminal_code)
        if checked < str(terminal["commissioned_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes terminal"
                f" {terminal_code}'s commissioned_on {terminal['commissioned_on']}",
                code="nh3_check_before_terminal",
            )
        clash = store.fetch_one(
            "SELECT code FROM nh3_checks WHERE terminal_id = ?"
            " AND checked_on = ? AND status <> 'void'",
            (terminal["id"], checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"terminal {terminal_code} already has live check {clash['code']} on {checked}",
                code="nh3_check_duplicate_day",
            )
        health = check_health(
            str(terminal["transfer_mode"]),
            detector_coverage_bp,
            max_nh3_ppm,
            relief_coverage_bp,
            exclusion_breaches,
        )
        return entity.create_row(
            store,
            actor,
            table="nh3_checks",
            label="safety check",
            values={
                "code": code,
                "terminal_id": terminal["id"],
                "status": "recorded",
                "checked_on": checked,
                "detector_coverage_bp": detector_coverage_bp,
                "max_nh3_ppm": max_nh3_ppm,
                "relief_coverage_bp": relief_coverage_bp,
                "exclusion_breaches": exclusion_breaches,
                "health": health,
                "result": derive_result(health),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="nh3check.add",
            entity="nh3_check",
            detail=f"{terminal_code} {health}",
            present_row=lambda s, c: get_check(s, c),
        )


def set_check_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CHECK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = check_row(store, code)
        entity.check_transition("safety check", code, str(row["status"]), target, CHECK_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "safety check", code, "recorded", "verify it"
            )
            if day < str(row["checked_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes checked_on {row['checked_on']}",
                    code="nh3_check_verified_before_check",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="nh3_checks",
            label="safety check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="nh3check.status",
            entity="nh3_check",
            extra=extra,
        )
        return get_check(store, code)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed checks that passed, in bp."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
