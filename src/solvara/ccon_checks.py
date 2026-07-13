"""Chamber checks: the evidence a chamber may cure at all.

A check is one dated inspection of one chamber's curing
integrity: measured seal leak, CO2 sensor coverage, chamber
pressure and humidity. Health is derived, never typed: sound
when every measure sits inside the sound band, stop when any
measure breaches the stop band (a leaking seal or a dead
sensor array means the uptake figure is guesswork, and a
near-pure CO2 atmosphere is an asphyxiation hazard besides),
watch between. The bands tighten for sealed chambers, which
run the highest concentration. A stop check fails; sound and
watch pass, with watch carried into the chamber report as a
concern until fresher evidence replaces it. One live check
per chamber per day. Verification is second-person; a recorded
check may be voided, a verified one is the record.
"""

from __future__ import annotations

from solvara import ccon_chambers as chambers
from solvara import entity, errors, validate
from solvara.ccon_chambers import require_range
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
# Bands per mode: (max seal leak bp, min sensor coverage bp,
# min pressure milli-bar, humidity floor bp, humidity cap bp).
SOUND_BAND = {
    "sealed": (50, 9_900, 1_100, 6_000, 9_500),
    "tunnel": (100, 9_500, 1_050, 5_500, 9_500),
    "drum": (200, 9_500, 1_020, 5_000, 9_800),
}
STOP_BAND = {
    "sealed": (500, 9_000, 1_000, 3_000, 9_900),
    "tunnel": (1_000, 8_000, 980, 2_500, 9_900),
    "drum": (2_000, 8_000, 950, 2_000, 10_000),
}

_SELECT = (
    "SELECT ccon_checks.*, ccon_chambers.code AS chamber_code,"
    " ccon_chambers.chamber_mode AS chamber_mode,"
    " sites.code AS site_code"
    " FROM ccon_checks"
    " JOIN ccon_chambers ON ccon_chambers.id = ccon_checks.chamber_id"
    " JOIN sites ON sites.id = ccon_chambers.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("chamber", "chamber_code"),
    ("site", "site_code"),
    "chamber_mode",
    "status",
    "checked_on",
    "seal_leak_bp",
    "sensor_coverage_bp",
    "pressure_milli_bar",
    "humidity_bp",
    "health",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(_SELECT, "ccon_checks", "chamber check", "ccon_check_not_found")


def check_health(
    chamber_mode: str,
    seal_leak_bp: int,
    sensor_coverage_bp: int,
    pressure_milli_bar: int,
    humidity_bp: int,
) -> str:
    """Sound/watch/stop from the measured chamber evidence."""
    mode = validate.require_choice(chamber_mode, chambers.CHAMBER_MODES, "chamber_mode")
    stop_leak, stop_cov, stop_pressure, stop_hum_lo, stop_hum_hi = STOP_BAND[mode]
    if (
        seal_leak_bp > stop_leak
        or sensor_coverage_bp < stop_cov
        or pressure_milli_bar < stop_pressure
        or humidity_bp < stop_hum_lo
        or humidity_bp > stop_hum_hi
    ):
        return "stop"
    sound_leak, sound_cov, sound_pressure, sound_hum_lo, sound_hum_hi = SOUND_BAND[mode]
    if (
        seal_leak_bp <= sound_leak
        and sensor_coverage_bp >= sound_cov
        and pressure_milli_bar >= sound_pressure
        and sound_hum_lo <= humidity_bp <= sound_hum_hi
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
    "ccon_checks.checked_on, ccon_checks.code",
    (
        ("chamber_code", "ccon_chambers.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("health", "ccon_checks.health", validate.choice_filter(HEALTHS, "health")),
        ("result", "ccon_checks.result", validate.choice_filter(RESULTS, "result")),
        ("status", "ccon_checks.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    chamber_code: str,
    checked_on: str,
    seal_leak_bp: int,
    sensor_coverage_bp: int,
    pressure_milli_bar: int,
    humidity_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    checked = parse_day(checked_on, "checked_on").isoformat()
    require_range("seal_leak_bp", seal_leak_bp, 0, 10_000)
    require_range("sensor_coverage_bp", sensor_coverage_bp, 0, 10_000)
    require_range("pressure_milli_bar", pressure_milli_bar, 0, 100_000)
    require_range("humidity_bp", humidity_bp, 0, 10_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        chamber = chambers.require_open_chamber(store, chamber_code)
        if checked < str(chamber["commissioned_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes chamber"
                f" {chamber_code}'s commissioned_on {chamber['commissioned_on']}",
                code="ccon_check_before_chamber",
            )
        clash = store.fetch_one(
            "SELECT code FROM ccon_checks WHERE chamber_id = ?"
            " AND checked_on = ? AND status <> 'void'",
            (chamber["id"], checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"chamber {chamber_code} already has live check {clash['code']} on {checked}",
                code="ccon_check_duplicate_day",
            )
        health = check_health(
            str(chamber["chamber_mode"]),
            seal_leak_bp,
            sensor_coverage_bp,
            pressure_milli_bar,
            humidity_bp,
        )
        return entity.create_row(
            store,
            actor,
            table="ccon_checks",
            label="chamber check",
            values={
                "code": code,
                "chamber_id": chamber["id"],
                "status": "recorded",
                "checked_on": checked,
                "seal_leak_bp": seal_leak_bp,
                "sensor_coverage_bp": sensor_coverage_bp,
                "pressure_milli_bar": pressure_milli_bar,
                "humidity_bp": humidity_bp,
                "health": health,
                "result": derive_result(health),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="cconcheck.add",
            entity="ccon_check",
            detail=f"{chamber_code} {health}",
            present_row=lambda s, c: get_check(s, c),
        )


def set_check_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CHECK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = check_row(store, code)
        entity.check_transition(
            "chamber check", code, str(row["status"]), target, CHECK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "chamber check", code, "recorded", "verify it"
            )
            if day < str(row["checked_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes checked_on {row['checked_on']}",
                    code="ccon_check_verified_before_check",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ccon_checks",
            label="chamber check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="cconcheck.status",
            entity="ccon_check",
            extra=extra,
        )
        return get_check(store, code)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed checks that passed, in bp."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
