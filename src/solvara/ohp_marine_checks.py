"""Marine safety checks: the evidence a platform may produce.

A check is one dated inspection of one platform's marine safety
state: measured wave height, wind speed and visibility, hydrogen
gas-detector coverage, and lifeboat capacity against persons on
board. Health is derived, never typed: sound when every measure
sits inside the sound band, stop when any measure breaches the
stop band (a blind gas detector over an electrolyser hall, or
lifeboats for fewer people than are aboard, means production
stops whatever the weather), watch between. The weather bands
tighten for floating platforms, which move with the sea a fixed
jacket shrugs off. A stop check fails; sound and watch pass, with
watch carried into the platform report as a concern until
fresher evidence replaces it. One live check per platform per
day. Verification is second-person; a recorded check may be
voided, a verified one is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ohp_platforms as platforms
from solvara.ohp_platforms import require_range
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
# Bands per motion class: (max wave milli-m, max wind milli-m/s,
# min visibility m, min gas-detector coverage bp, min lifeboat
# capacity bp of persons on board).
SOUND_BAND = {
    "fixed": (2_500, 15_000, 5_000, 9_900, 10_000),
    "floating": (2_000, 12_000, 8_000, 9_900, 10_000),
}
STOP_BAND = {
    "fixed": (6_000, 28_000, 1_000, 9_000, 10_000),
    "floating": (4_500, 24_000, 2_000, 9_500, 10_000),
}

_SELECT = (
    "SELECT ohp_marine_checks.*, ohp_platforms.code AS platform_code,"
    " ohp_platforms.platform_kind AS platform_kind,"
    " sites.code AS site_code"
    " FROM ohp_marine_checks"
    " JOIN ohp_platforms ON ohp_platforms.id = ohp_marine_checks.platform_id"
    " JOIN sites ON sites.id = ohp_platforms.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("platform", "platform_code"),
    ("site", "site_code"),
    "platform_kind",
    "status",
    "checked_on",
    "wave_height_m_milli",
    "wind_speed_m_s_milli",
    "visibility_m",
    "gas_detector_coverage_bp",
    "lifeboat_capacity_bp",
    "health",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(
    _SELECT, "ohp_marine_checks", "marine safety check", "ohp_marine_check_not_found"
)


def motion_class(platform_kind: str) -> str:
    """Fixed or floating: the motion class a check is judged by."""
    kind = validate.require_choice(platform_kind, platforms.PLATFORM_KINDS, "platform_kind")
    return "floating" if kind in platforms.FLOATING_KINDS else "fixed"


def check_health(
    platform_kind: str,
    wave_height_m_milli: int,
    wind_speed_m_s_milli: int,
    visibility_m: int,
    gas_detector_coverage_bp: int,
    lifeboat_capacity_bp: int,
) -> str:
    """Sound/watch/stop from the measured marine safety evidence."""
    motion = motion_class(platform_kind)
    stop_wave, stop_wind, stop_vis, stop_gas, stop_boat = STOP_BAND[motion]
    if (
        wave_height_m_milli > stop_wave
        or wind_speed_m_s_milli > stop_wind
        or visibility_m < stop_vis
        or gas_detector_coverage_bp < stop_gas
        or lifeboat_capacity_bp < stop_boat
    ):
        return "stop"
    sound_wave, sound_wind, sound_vis, sound_gas, sound_boat = SOUND_BAND[motion]
    if (
        wave_height_m_milli <= sound_wave
        and wind_speed_m_s_milli <= sound_wind
        and visibility_m >= sound_vis
        and gas_detector_coverage_bp >= sound_gas
        and lifeboat_capacity_bp >= sound_boat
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
    "ohp_marine_checks.checked_on, ohp_marine_checks.code",
    (
        ("platform_code", "ohp_platforms.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("health", "ohp_marine_checks.health", validate.choice_filter(HEALTHS, "health")),
        ("result", "ohp_marine_checks.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "ohp_marine_checks.status",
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
    platform_code: str,
    checked_on: str,
    wave_height_m_milli: int,
    wind_speed_m_s_milli: int,
    visibility_m: int,
    gas_detector_coverage_bp: int,
    lifeboat_capacity_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    checked = parse_day(checked_on, "checked_on").isoformat()
    require_range("wave_height_m_milli", wave_height_m_milli, 0, 50_000)
    require_range("wind_speed_m_s_milli", wind_speed_m_s_milli, 0, 80_000)
    require_range("visibility_m", visibility_m, 0, 100_000)
    require_range("gas_detector_coverage_bp", gas_detector_coverage_bp, 0, 10_000)
    require_range("lifeboat_capacity_bp", lifeboat_capacity_bp, 0, 20_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        platform = platforms.require_open_platform(store, platform_code)
        if checked < str(platform["commissioned_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes platform {platform_code}'s"
                f" commissioned_on {platform['commissioned_on']}",
                code="ohp_marine_check_before_platform",
            )
        clash = store.fetch_one(
            "SELECT code FROM ohp_marine_checks WHERE platform_id = ?"
            " AND checked_on = ? AND status <> 'void'",
            (platform["id"], checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"platform {platform_code} already has live marine check"
                f" {clash['code']} on {checked}",
                code="ohp_marine_check_duplicate_day",
            )
        health = check_health(
            str(platform["platform_kind"]),
            wave_height_m_milli,
            wind_speed_m_s_milli,
            visibility_m,
            gas_detector_coverage_bp,
            lifeboat_capacity_bp,
        )
        return entity.create_row(
            store,
            actor,
            table="ohp_marine_checks",
            label="marine safety check",
            values={
                "code": code,
                "platform_id": platform["id"],
                "status": "recorded",
                "checked_on": checked,
                "wave_height_m_milli": wave_height_m_milli,
                "wind_speed_m_s_milli": wind_speed_m_s_milli,
                "visibility_m": visibility_m,
                "gas_detector_coverage_bp": gas_detector_coverage_bp,
                "lifeboat_capacity_bp": lifeboat_capacity_bp,
                "health": health,
                "result": derive_result(health),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="ohpmarine.add",
            entity="ohp_marine_check",
            detail=f"{platform_code} {health}",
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
            "marine safety check", code, str(row["status"]), target, CHECK_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row,
                "created_by",
                actor,
                "marine safety check",
                code,
                "recorded",
                "verify it",
            )
            if day < str(row["checked_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes checked_on {row['checked_on']}",
                    code="ohp_marine_check_verified_before_check",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ohp_marine_checks",
            label="marine safety check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="ohpmarine.status",
            entity="ohp_marine_check",
            extra=extra,
        )
        return get_check(store, code)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed marine checks that passed, in bp."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
