"""Dynamic rating assessments: weather in, capacity out.

Each assessment records the measured conditions on a line —
ambient temperature, wind speed, solar irradiance and conductor
temperature — and derives the dynamic rating from them, never from
a typed number. Wind cooling lifts the rating above the static
nameplate, hot still sunny weather pulls it below, and a conductor
running past its temperature limit derates hardest. The result is
clamped inside the line envelope: never above the emergency
rating, never below half the static rating. Verification is
second-person, and only a verified assessment raises (or lowers)
the ceiling capacity bookings confirm against.
"""

from __future__ import annotations

from solvara import dlr_lines as lines
from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

ASSESSMENT_STATUSES = ("recorded", "verified", "void")
ASSESSMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
LIMITING_FACTORS = (
    "ambient_temperature",
    "wind_cooling",
    "solar_heating",
    "conductor_limit",
    "emergency_cap",
    "static_floor",
)

_SELECT = (
    "SELECT dlr_assessments.*, dlr_lines.code AS line_code,"
    " dlr_lines.static_rating_w AS static_rating_w,"
    " dlr_lines.emergency_rating_w AS emergency_rating_w,"
    " dlr_lines.max_conductor_temp_tenths AS max_conductor_temp_tenths"
    " FROM dlr_assessments"
    " JOIN dlr_lines ON dlr_lines.id = dlr_assessments.line_id"
)
_SPEC: entity.Spec = (
    "code",
    ("line", "line_code"),
    "assessed_on",
    "ambient_temp_tenths",
    entity.tenths_field("ambient_temp_c", "ambient_temp_tenths"),
    "wind_speed_tenths",
    entity.tenths_field("wind_speed_m_s", "wind_speed_tenths"),
    "solar_w_m2",
    "conductor_temp_tenths",
    entity.tenths_field("conductor_temp_c", "conductor_temp_tenths"),
    "dynamic_rating_w",
    entity.kw_field("dynamic_rating_kw", "dynamic_rating_w"),
    "static_rating_w",
    "limiting_factor",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
assessment_row = entity.row_lookup(
    _SELECT, "dlr_assessments", "rating assessment", "dlr_assessment_not_found"
)


def derive_rating(
    *,
    static_rating_w: int,
    emergency_rating_w: int,
    max_conductor_temp_tenths: int,
    ambient_temp_tenths: int,
    wind_speed_tenths: int,
    solar_w_m2: int,
    conductor_temp_tenths: int,
) -> tuple[int, str]:
    """Dynamic rating (W) and limiting factor from measured weather.

    Integer basis-point arithmetic throughout: wind cooling adds up
    to +30% at 10 m/s, ambient heat above 25C and solar gain pull
    the rating down, cold air lifts it, and a conductor past its
    limit derates 1% per degree of excess. The factor is clamped
    to 50%..140% of static before the emergency cap applies.
    """
    wind_bp = min(wind_speed_tenths, 100) * 30
    if ambient_temp_tenths > 250:
        ambient_bp = -(ambient_temp_tenths - 250) * 8
    else:
        ambient_bp = (250 - ambient_temp_tenths) * 4
    solar_bp = -solar_w_m2 * 2
    excess_tenths = conductor_temp_tenths - max_conductor_temp_tenths
    conductor_bp = -excess_tenths * 10 if excess_tenths > 0 else 0
    factor_bp = 10_000 + wind_bp + ambient_bp + solar_bp + conductor_bp
    clamped_bp = max(5_000, min(14_000, factor_bp))
    rating_w = half_up_div(static_rating_w * clamped_bp, 10_000)
    if rating_w > emergency_rating_w:
        return emergency_rating_w, "emergency_cap"
    if factor_bp < 5_000:
        return rating_w, "static_floor"
    if conductor_bp:
        return rating_w, "conductor_limit"
    penalties = {
        "ambient_temperature": -ambient_bp,
        "solar_heating": -solar_bp,
    }
    worst = max(penalties, key=lambda name: penalties[name])
    if penalties[worst] > wind_bp:
        return rating_w, worst
    return rating_w, "wind_cooling"


def present_assessment(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented["uplift_bp"] = ratio_bp(
        int(row["dynamic_rating_w"]) - int(row["static_rating_w"]),
        int(row["static_rating_w"]),
    )
    presented["conductor_overtemp"] = int(row["conductor_temp_tenths"]) > int(
        row["max_conductor_temp_tenths"]
    )
    return presented


get_assessment = entity.derived_presenter(assessment_row, present_assessment)
list_assessments = entity.presenting_lister(
    "list_assessments",
    _SELECT,
    _SPEC,
    "dlr_assessments.assessed_on, dlr_assessments.code",
    (
        ("line_code", "dlr_lines.code", validate.optional_code),
        (
            "status",
            "dlr_assessments.status",
            validate.choice_filter(ASSESSMENT_STATUSES, "status"),
        ),
        (
            "limiting_factor",
            "dlr_assessments.limiting_factor",
            validate.choice_filter(LIMITING_FACTORS, "limiting_factor"),
        ),
    ),
    get_assessment,
)


def _range(value: int, low: int, high: int, field: str) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{field} must be between {low} and {high}",
            code="dlr_assessment_out_of_range",
        )


def add_assessment(
    store: Store,
    actor: str,
    *,
    code: str,
    line_code: str,
    assessed_on: str,
    ambient_temp_tenths: int,
    wind_speed_tenths: int,
    solar_w_m2: int,
    conductor_temp_tenths: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    assessed = parse_day(assessed_on, "assessed_on").isoformat()
    _range(ambient_temp_tenths, -600, 600, "ambient_temp")
    _range(wind_speed_tenths, 0, 600, "wind_speed")
    _range(solar_w_m2, 0, 1500, "solar")
    _range(conductor_temp_tenths, 0, 3000, "conductor_temp")
    note = validate.optional_text(note, "note")
    with store.transaction():
        line = lines.require_line(store, line_code, active=True)
        rating_w, limiting = derive_rating(
            static_rating_w=int(line["static_rating_w"]),
            emergency_rating_w=int(line["emergency_rating_w"]),
            max_conductor_temp_tenths=int(line["max_conductor_temp_tenths"]),
            ambient_temp_tenths=ambient_temp_tenths,
            wind_speed_tenths=wind_speed_tenths,
            solar_w_m2=solar_w_m2,
            conductor_temp_tenths=conductor_temp_tenths,
        )
        return entity.create_row(
            store,
            actor,
            table="dlr_assessments",
            label="rating assessment",
            values={
                "code": code,
                "line_id": line["id"],
                "assessed_on": assessed,
                "ambient_temp_tenths": ambient_temp_tenths,
                "wind_speed_tenths": wind_speed_tenths,
                "solar_w_m2": solar_w_m2,
                "conductor_temp_tenths": conductor_temp_tenths,
                "dynamic_rating_w": rating_w,
                "limiting_factor": limiting,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="dlrassess.add",
            entity="dlr_assessment",
            detail=f"{line_code} dynamic {rating_w}W limited by {limiting}",
            present_row=lambda s, c: get_assessment(s, c),
        )


def set_assessment_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, ASSESSMENT_STATUSES, "status")
    verified_on = day_or_today(on, "on") if target == "verified" else None
    if on is not None and target != "verified":
        parse_day(on, "on")
    with store.transaction():
        row: Row = assessment_row(store, code)

        def guard() -> None:
            if target == "verified":
                entity.require_second_person(
                    row["created_by"],
                    actor,
                    "the person who recorded the assessment cannot verify it",
                )
                if str(verified_on) < str(row["assessed_on"]):
                    raise errors.ValidationError(
                        "verification date precedes assessed_on",
                        code="dlr_verified_before_assessment",
                    )

        extra: dict[str, object] = {}
        if target == "verified":
            extra = {"verified_by": actor, "verified_on": verified_on}
        entity.apply_status_change(
            store,
            actor,
            table="dlr_assessments",
            label="rating assessment",
            row=row,
            target=target,
            transitions=ASSESSMENT_TRANSITIONS,
            audit_action="dlrassess.status",
            entity="dlr_assessment",
            guard=guard,
            extra=extra,
        )
        return get_assessment(store, code)


def verified_ceiling_w(store: Store, line: Row) -> tuple[int, str | None]:
    """Booking ceiling: latest verified dynamic rating, else static.

    Returns the ceiling in watts and the assessment code it came
    from (None when the static rating is the ceiling).
    """
    latest = store.fetch_one(
        "SELECT code, dynamic_rating_w FROM dlr_assessments"
        " WHERE line_id = ? AND status = 'verified'"
        " ORDER BY assessed_on DESC, id DESC LIMIT 1",
        (line["id"],),
    )
    if latest is None:
        return int(line["static_rating_w"]), None
    return int(latest["dynamic_rating_w"]), str(latest["code"])
