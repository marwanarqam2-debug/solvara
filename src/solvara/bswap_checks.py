"""Safety checks: the evidence a station may swap at all.

A check is one dated inspection of one station's swap safety:
measured connector wear, thermal-sensor coverage over the
rack, coolant leak and insulation resistance. Health is
derived, never typed: sound when every measure sits inside
the sound band, stop when any measure breaches the stop band
(a worn connector arcs under load, a blind thermal array
misses a pack going into runaway on the rack, and weak
insulation puts pack voltage on the lift), watch between.
The bands tighten for robotic stations, which run unattended
at the highest throughput. A stop check fails; sound and
watch pass, with watch carried into the station report as a
concern until fresher evidence replaces it. One live check
per station per day. Verification is second-person; a
recorded check may be voided, a verified one is the record.
"""

from __future__ import annotations

from solvara import bswap_stations as stations
from solvara import entity, errors, validate
from solvara.bswap_stations import require_range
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
# Bands per mode: (max connector wear bp, min thermal
# coverage bp, max coolant leak bp, min insulation mohm).
SOUND_BAND = {
    "robotic": (1_000, 9_900, 100, 5_000),
    "drive_through": (1_500, 9_800, 200, 4_000),
    "manual_assist": (2_000, 9_500, 500, 2_500),
}
STOP_BAND = {
    "robotic": (4_000, 9_000, 1_000, 1_000),
    "drive_through": (5_000, 8_500, 2_000, 800),
    "manual_assist": (6_000, 8_000, 3_000, 500),
}

_SELECT = (
    "SELECT bswap_checks.*, bswap_stations.code AS station_code,"
    " bswap_stations.swap_mode AS swap_mode,"
    " sites.code AS site_code"
    " FROM bswap_checks"
    " JOIN bswap_stations ON bswap_stations.id = bswap_checks.station_id"
    " JOIN sites ON sites.id = bswap_stations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("station", "station_code"),
    ("site", "site_code"),
    "swap_mode",
    "status",
    "checked_on",
    "connector_wear_bp",
    "thermal_coverage_bp",
    "coolant_leak_bp",
    "insulation_mohm",
    "health",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(_SELECT, "bswap_checks", "safety check", "bswap_check_not_found")


def check_health(
    swap_mode: str,
    connector_wear_bp: int,
    thermal_coverage_bp: int,
    coolant_leak_bp: int,
    insulation_mohm: int,
) -> str:
    """Sound/watch/stop from the measured station evidence."""
    mode = validate.require_choice(swap_mode, stations.SWAP_MODES, "swap_mode")
    stop_wear, stop_cov, stop_leak, stop_insul = STOP_BAND[mode]
    if (
        connector_wear_bp > stop_wear
        or thermal_coverage_bp < stop_cov
        or coolant_leak_bp > stop_leak
        or insulation_mohm < stop_insul
    ):
        return "stop"
    sound_wear, sound_cov, sound_leak, sound_insul = SOUND_BAND[mode]
    if (
        connector_wear_bp <= sound_wear
        and thermal_coverage_bp >= sound_cov
        and coolant_leak_bp <= sound_leak
        and insulation_mohm >= sound_insul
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
    "bswap_checks.checked_on, bswap_checks.code",
    (
        ("station_code", "bswap_stations.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("health", "bswap_checks.health", validate.choice_filter(HEALTHS, "health")),
        ("result", "bswap_checks.result", validate.choice_filter(RESULTS, "result")),
        ("status", "bswap_checks.status", validate.choice_filter(CHECK_STATUSES, "status")),
    ),
    get_check,
)


def add_check(
    store: Store,
    actor: str,
    *,
    code: str,
    station_code: str,
    checked_on: str,
    connector_wear_bp: int,
    thermal_coverage_bp: int,
    coolant_leak_bp: int,
    insulation_mohm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    checked = parse_day(checked_on, "checked_on").isoformat()
    require_range("connector_wear_bp", connector_wear_bp, 0, 10_000)
    require_range("thermal_coverage_bp", thermal_coverage_bp, 0, 10_000)
    require_range("coolant_leak_bp", coolant_leak_bp, 0, 10_000)
    require_range("insulation_mohm", insulation_mohm, 0, 100_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        station = stations.require_open_station(store, station_code)
        if checked < str(station["commissioned_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes station"
                f" {station_code}'s commissioned_on {station['commissioned_on']}",
                code="bswap_check_before_station",
            )
        clash = store.fetch_one(
            "SELECT code FROM bswap_checks WHERE station_id = ?"
            " AND checked_on = ? AND status <> 'void'",
            (station["id"], checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"station {station_code} already has live check {clash['code']} on {checked}",
                code="bswap_check_duplicate_day",
            )
        health = check_health(
            str(station["swap_mode"]),
            connector_wear_bp,
            thermal_coverage_bp,
            coolant_leak_bp,
            insulation_mohm,
        )
        return entity.create_row(
            store,
            actor,
            table="bswap_checks",
            label="safety check",
            values={
                "code": code,
                "station_id": station["id"],
                "status": "recorded",
                "checked_on": checked,
                "connector_wear_bp": connector_wear_bp,
                "thermal_coverage_bp": thermal_coverage_bp,
                "coolant_leak_bp": coolant_leak_bp,
                "insulation_mohm": insulation_mohm,
                "health": health,
                "result": derive_result(health),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="bswapcheck.add",
            entity="bswap_check",
            detail=f"{station_code} {health}",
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
                    code="bswap_check_verified_before_check",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="bswap_checks",
            label="safety check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="bswapcheck.status",
            entity="bswap_check",
            extra=extra,
        )
        return get_check(store, code)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed checks that passed, in bp."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
