"""Safety checks: the evidence a terminal may bunker at all.

A check is one dated inspection of one terminal's bunkering
safety systems: measured leak concentration, gas-detector
coverage, emergency-shutdown response time and hose test
pressure. Health is derived, never typed: sound when every
measure sits inside the sound band, stop when any measure
breaches the stop band (a leak or a dead detector array at an
ammonia terminal is not a paperwork matter), watch between.
The bands tighten for ammonia, whose toxicity makes the same
leak a different event than at a methanol terminal. A stop
check fails; sound and watch pass, with watch carried into the
terminal report as a concern until fresher evidence replaces
it. One live check per terminal per day. Verification is
second-person; a recorded check may be voided, a verified one
is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import gcb_terminals as terminals
from solvara.gcb_terminals import require_range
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
# Sound band per fuel: (max leak ppm, min detector coverage bp,
# max ESD response seconds, min hose pressure milli-bar).
SOUND_BAND = {
    "methanol": (100, 9_500, 30, 8_000),
    "ammonia": (25, 9_900, 15, 12_000),
}
# Stop band per fuel: breaching any one measure stops bunkering.
STOP_BAND = {
    "methanol": (1_000, 8_000, 120, 4_000),
    "ammonia": (300, 9_000, 60, 6_000),
}

_SELECT = (
    "SELECT gcb_safety_checks.*, gcb_terminals.code AS terminal_code,"
    " gcb_terminals.fuel_kind AS fuel_kind,"
    " sites.code AS site_code"
    " FROM gcb_safety_checks"
    " JOIN gcb_terminals ON gcb_terminals.id = gcb_safety_checks.terminal_id"
    " JOIN sites ON sites.id = gcb_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("terminal", "terminal_code"),
    ("site", "site_code"),
    "fuel_kind",
    "status",
    "checked_on",
    "leak_ppm",
    "detector_coverage_bp",
    "esd_response_seconds",
    "hose_pressure_milli_bar",
    "health",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(
    _SELECT, "gcb_safety_checks", "safety check", "gcb_safety_check_not_found"
)


def safety_health(
    fuel_kind: str,
    leak_ppm: int,
    detector_coverage_bp: int,
    esd_response_seconds: int,
    hose_pressure_milli_bar: int,
) -> str:
    """Sound/watch/stop from the measured safety evidence."""
    fuel = validate.require_choice(fuel_kind, terminals.FUEL_KINDS, "fuel_kind")
    stop_leak, stop_coverage, stop_esd, stop_hose = STOP_BAND[fuel]
    if (
        leak_ppm > stop_leak
        or detector_coverage_bp < stop_coverage
        or esd_response_seconds > stop_esd
        or hose_pressure_milli_bar < stop_hose
    ):
        return "stop"
    sound_leak, sound_coverage, sound_esd, sound_hose = SOUND_BAND[fuel]
    if (
        leak_ppm <= sound_leak
        and detector_coverage_bp >= sound_coverage
        and esd_response_seconds <= sound_esd
        and hose_pressure_milli_bar >= sound_hose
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
    "gcb_safety_checks.checked_on, gcb_safety_checks.code",
    (
        ("terminal_code", "gcb_terminals.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("health", "gcb_safety_checks.health", validate.choice_filter(HEALTHS, "health")),
        ("result", "gcb_safety_checks.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "gcb_safety_checks.status",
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
    terminal_code: str,
    checked_on: str,
    leak_ppm: int,
    detector_coverage_bp: int,
    esd_response_seconds: int,
    hose_pressure_milli_bar: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    checked = parse_day(checked_on, "checked_on").isoformat()
    require_range("leak_ppm", leak_ppm, 0, 100_000)
    require_range("detector_coverage_bp", detector_coverage_bp, 0, 10_000)
    require_range("esd_response_seconds", esd_response_seconds, 0, 3_600)
    require_range("hose_pressure_milli_bar", hose_pressure_milli_bar, 0, 100_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        terminal = terminals.require_open_terminal(store, terminal_code)
        if checked < str(terminal["commissioned_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes terminal"
                f" {terminal_code}'s commissioned_on"
                f" {terminal['commissioned_on']}",
                code="gcb_safety_before_terminal",
            )
        clash = store.fetch_one(
            "SELECT code FROM gcb_safety_checks WHERE terminal_id = ?"
            " AND checked_on = ? AND status <> 'void'",
            (terminal["id"], checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"terminal {terminal_code} already has live safety"
                f" check {clash['code']} on {checked}",
                code="gcb_safety_duplicate_day",
            )
        health = safety_health(
            str(terminal["fuel_kind"]),
            leak_ppm,
            detector_coverage_bp,
            esd_response_seconds,
            hose_pressure_milli_bar,
        )
        return entity.create_row(
            store,
            actor,
            table="gcb_safety_checks",
            label="safety check",
            values={
                "code": code,
                "terminal_id": terminal["id"],
                "status": "recorded",
                "checked_on": checked,
                "leak_ppm": leak_ppm,
                "detector_coverage_bp": detector_coverage_bp,
                "esd_response_seconds": esd_response_seconds,
                "hose_pressure_milli_bar": hose_pressure_milli_bar,
                "health": health,
                "result": derive_result(health),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="gcbsafety.add",
            entity="gcb_safety_check",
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
                    code="gcb_safety_verified_before_check",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="gcb_safety_checks",
            label="safety check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="gcbsafety.status",
            entity="gcb_safety_check",
            extra=extra,
        )
        return get_check(store, code)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed checks that passed, in bp."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
