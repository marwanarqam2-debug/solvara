"""Water-quality checks: the evidence the loop may circulate.

A check is one dated sample of one plant's recovery-loop
water: pH, conductivity, hardness and legionella count.
Health is derived, never typed: sound when every measure sits
inside the sound band, stop when any measure breaches the
stop band (a legionella bloom or a scaling loop is not a
paperwork matter), watch between. The bands tighten for
immersion plants, whose dielectric fluid and direct-contact
hardware make the same excursion a different event than in an
air-side coil loop. A stop check fails; sound and watch pass,
with watch carried into the plant report as a concern until
fresher evidence replaces it. One live check per plant per
day. Verification is second-person; a recorded check may be
voided, a verified one is the record.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import dcw_plants as plants
from solvara.dcw_plants import require_range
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
# Sound band per source: (min pH milli, max pH milli, max
# conductivity uS/cm, max hardness milli-mg/l, max legionella
# cfu/l). Immersion loops are held tightest.
SOUND_BAND = {
    "crac_air": (6_500, 8_500, 2_500, 300_000, 100),
    "liquid_loop": (6_800, 8_200, 1_500, 200_000, 100),
    "immersion": (7_000, 8_000, 1_000, 100_000, 50),
}
# Stop band per source: breaching any one measure stops the
# loop until the water is treated and resampled.
STOP_BAND = {
    "crac_air": (6_000, 9_000, 5_000, 600_000, 1_000),
    "liquid_loop": (6_200, 8_800, 3_500, 450_000, 1_000),
    "immersion": (6_500, 8_500, 2_500, 300_000, 500),
}

_SELECT = (
    "SELECT dcw_water_checks.*, dcw_plants.code AS plant_code,"
    " dcw_plants.source_kind AS source_kind,"
    " sites.code AS site_code"
    " FROM dcw_water_checks"
    " JOIN dcw_plants ON dcw_plants.id = dcw_water_checks.plant_id"
    " JOIN sites ON sites.id = dcw_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "source_kind",
    "status",
    "checked_on",
    "ph_milli",
    "conductivity_us_cm",
    "hardness_mg_l_milli",
    "legionella_cfu_l",
    "health",
    "result",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
check_row = entity.row_lookup(
    _SELECT, "dcw_water_checks", "water check", "dcw_water_check_not_found"
)


def water_health(
    source_kind: str,
    ph_milli: int,
    conductivity_us_cm: int,
    hardness_mg_l_milli: int,
    legionella_cfu_l: int,
) -> str:
    """Sound/watch/stop from the measured loop-water evidence."""
    source = validate.require_choice(source_kind, plants.SOURCE_KINDS, "source_kind")
    stop_low, stop_high, stop_cond, stop_hard, stop_leg = STOP_BAND[source]
    if (
        ph_milli < stop_low
        or ph_milli > stop_high
        or conductivity_us_cm > stop_cond
        or hardness_mg_l_milli > stop_hard
        or legionella_cfu_l > stop_leg
    ):
        return "stop"
    sound_low, sound_high, sound_cond, sound_hard, sound_leg = SOUND_BAND[source]
    if (
        sound_low <= ph_milli <= sound_high
        and conductivity_us_cm <= sound_cond
        and hardness_mg_l_milli <= sound_hard
        and legionella_cfu_l <= sound_leg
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
    "dcw_water_checks.checked_on, dcw_water_checks.code",
    (
        ("plant_code", "dcw_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("health", "dcw_water_checks.health", validate.choice_filter(HEALTHS, "health")),
        ("result", "dcw_water_checks.result", validate.choice_filter(RESULTS, "result")),
        (
            "status",
            "dcw_water_checks.status",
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
    plant_code: str,
    checked_on: str,
    ph_milli: int,
    conductivity_us_cm: int,
    hardness_mg_l_milli: int,
    legionella_cfu_l: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    checked = parse_day(checked_on, "checked_on").isoformat()
    require_range("ph_milli", ph_milli, 0, 14_000)
    require_range("conductivity_us_cm", conductivity_us_cm, 0, 200_000)
    require_range("hardness_mg_l_milli", hardness_mg_l_milli, 0, 2_000_000)
    require_range("legionella_cfu_l", legionella_cfu_l, 0, 10_000_000)
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = plants.require_open_plant(store, plant_code)
        if checked < str(plant["commissioned_on"]):
            raise errors.ValidationError(
                f"checked_on {checked} precedes plant"
                f" {plant_code}'s commissioned_on"
                f" {plant['commissioned_on']}",
                code="dcw_water_before_plant",
            )
        clash = store.fetch_one(
            "SELECT code FROM dcw_water_checks WHERE plant_id = ?"
            " AND checked_on = ? AND status <> 'void'",
            (plant["id"], checked),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"plant {plant_code} already has live water"
                f" check {clash['code']} on {checked}",
                code="dcw_water_duplicate_day",
            )
        health = water_health(
            str(plant["source_kind"]),
            ph_milli,
            conductivity_us_cm,
            hardness_mg_l_milli,
            legionella_cfu_l,
        )
        return entity.create_row(
            store,
            actor,
            table="dcw_water_checks",
            label="water check",
            values={
                "code": code,
                "plant_id": plant["id"],
                "status": "recorded",
                "checked_on": checked,
                "ph_milli": ph_milli,
                "conductivity_us_cm": conductivity_us_cm,
                "hardness_mg_l_milli": hardness_mg_l_milli,
                "legionella_cfu_l": legionella_cfu_l,
                "health": health,
                "result": derive_result(health),
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="dcwwater.add",
            entity="dcw_water_check",
            detail=f"{plant_code} {health}",
            present_row=lambda s, c: get_check(s, c),
        )


def set_check_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, CHECK_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = check_row(store, code)
        entity.check_transition("water check", code, str(row["status"]), target, CHECK_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "verified":
            entity.second_person(
                row, "created_by", actor, "water check", code, "recorded", "verify it"
            )
            if day < str(row["checked_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes checked_on {row['checked_on']}",
                    code="dcw_water_verified_before_check",
                )
            extra = {"verified_by": actor, "verified_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="dcw_water_checks",
            label="water check",
            row=row,
            target=target,
            transitions=CHECK_TRANSITIONS,
            audit_action="dcwwater.status",
            entity="dcw_water_check",
            extra=extra,
        )
        return get_check(store, code)


def pass_share_bp(checks: list[Payload]) -> int | None:
    """Share of listed checks that passed, in bp."""
    passed = sum(1 for row in checks if row["result"] == "pass")
    return ratio_bp(passed, len(checks))
