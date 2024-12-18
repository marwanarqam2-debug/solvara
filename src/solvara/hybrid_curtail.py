"""Curtailment allocation between co-located solar and wind.

When the grid operator instructs a hybrid plant below its shared
interconnection limit, the allowance that remains must be split
between the technologies by the rule the plant declared at
registration: pro-rata to what each could have generated, priority
to one technology, or an equal split with any unused half flowing
to the other side. The split derives from the recorded available
energy and the instructed limit, in exact watt-hours that always
sum to the allowance; it is never stored, so the same inputs
always reproduce the same allocation. Available energy is capped
at active nameplate over the window, instructed limits above the
interconnection limit are refused, and overlapping instructions
for one plant cannot both stand. Verification is second-person.
"""

from __future__ import annotations

from solvara import errors, hybrid, validate
from solvara.entity import SPEC_TAIL, create_row, presenting_lister, row_lookup
from solvara.entity_lifecycle import RECORDED_VERIFIED_LIFECYCLE, RECORDED_VERIFIED_STATUSES
from solvara.entity_present import Spec, kw_field, kwh_field, present
from solvara.hybrid_forecast import verified_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant
from solvara.units import ratio_bp, require_non_negative

CURTAILMENT_REASONS = ("grid_constraint", "negative_price", "maintenance", "emergency")
CURTAILMENT_STATUSES = RECORDED_VERIFIED_STATUSES
CURTAILMENT_TRANSITIONS = RECORDED_VERIFIED_LIFECYCLE
MAX_DURATION_MINUTES = 7 * 24 * 60


def allocate(
    allowed_wh: int, solar_available_wh: int, wind_available_wh: int, method: str
) -> tuple[int, int]:
    """Split an export allowance between solar and wind, exactly.

    Returns ``(solar_allowed_wh, wind_allowed_wh)`` summing to the
    lesser of the allowance and total available energy. Pro-rata
    floors the solar share and gives wind the remainder watt-hour;
    equal splits the allowance in half (solar takes an odd
    watt-hour) and redistributes whichever half a technology
    cannot use to the other.
    """
    method = validate.require_choice(method, hybrid.ALLOCATION_METHODS, "allocation_method")
    require_non_negative(allowed_wh, "allowed")
    require_non_negative(solar_available_wh, "solar_available")
    require_non_negative(wind_available_wh, "wind_available")
    total = solar_available_wh + wind_available_wh
    allowed = min(allowed_wh, total)
    if allowed == total:
        return solar_available_wh, wind_available_wh
    if method == "priority_solar":
        solar = min(solar_available_wh, allowed)
        return solar, min(wind_available_wh, allowed - solar)
    if method == "priority_wind":
        wind = min(wind_available_wh, allowed)
        return min(solar_available_wh, allowed - wind), wind
    if method == "equal":
        solar = min(solar_available_wh, (allowed + 1) // 2)
        wind = min(wind_available_wh, allowed - solar)
        solar = min(solar_available_wh, solar + (allowed - solar - wind))
        return solar, wind
    solar = allowed * solar_available_wh // total if total else 0
    return solar, allowed - solar


_SELECT = (
    "SELECT hyb_curtailments.*, hyb_plants.code AS plant_code,"
    " hyb_plants.interconnection_limit_w AS limit_w,"
    " hyb_plants.allocation_method AS allocation_method FROM hyb_curtailments"
    " JOIN hyb_plants ON hyb_plants.id = hyb_curtailments.plant_id"
)
_SPEC: Spec = (
    "code",
    ("plant", "plant_code"),
    "starts_at",
    "ends_at",
    "instructed_limit_w",
    kw_field("instructed_limit_kw", "instructed_limit_w"),
    "reason",
    "allocation_method",
    "solar_available_wh",
    kwh_field("solar_available_kwh", "solar_available_wh"),
    "wind_available_wh",
    kwh_field("wind_available_kwh", "wind_available_wh"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *SPEC_TAIL,
)
curtailment_row = row_lookup(_SELECT, "hyb_curtailments", "hybrid curtailment")


def duration_minutes(row: Row) -> int:
    start = parse_instant(str(row["starts_at"]), "starts_at")
    end = parse_instant(str(row["ends_at"]), "ends_at")
    return int((end - start).total_seconds()) // 60


def present_curtailment(_store: Store, row: Row) -> Payload:
    presented = present(row, _SPEC)
    minutes = duration_minutes(row)
    solar_wh, wind_wh = int(row["solar_available_wh"]), int(row["wind_available_wh"])
    available = solar_wh + wind_wh
    allowance = int(row["instructed_limit_w"]) * minutes // 60
    solar_allowed, wind_allowed = allocate(
        allowance, solar_wh, wind_wh, str(row["allocation_method"])
    )
    presented["duration_minutes"] = minutes
    presented["available_wh"] = available
    presented["allowed_wh"] = solar_allowed + wind_allowed
    presented["solar_allowed_wh"] = solar_allowed
    presented["wind_allowed_wh"] = wind_allowed
    presented["solar_curtailed_wh"] = solar_wh - solar_allowed
    presented["wind_curtailed_wh"] = wind_wh - wind_allowed
    presented["curtailed_wh"] = available - solar_allowed - wind_allowed
    presented["curtailment_bp"] = ratio_bp(available - solar_allowed - wind_allowed, available)
    presented["solar_curtailed_share_bp"] = ratio_bp(
        solar_wh - solar_allowed, available - solar_allowed - wind_allowed
    )
    return presented


def get_curtailment(store: Store, code: str) -> Payload:
    return present_curtailment(store, curtailment_row(store, code))


list_curtailments = presenting_lister(
    "list_curtailments",
    _SELECT,
    _SPEC,
    "hyb_curtailments.starts_at, hyb_curtailments.code",
    (
        ("plant_code", "hyb_plants.code", validate.optional_code),
        (
            "status",
            "hyb_curtailments.status",
            validate.choice_filter(CURTAILMENT_STATUSES, "status"),
        ),
        (
            "reason",
            "hyb_curtailments.reason",
            validate.choice_filter(CURTAILMENT_REASONS, "reason"),
        ),
    ),
    get_curtailment,
)


def add_curtailment(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    starts_at: str,
    ends_at: str,
    instructed_limit_w: int,
    reason: str,
    solar_available_wh: int,
    wind_available_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    reason = validate.require_choice(reason, CURTAILMENT_REASONS, "reason")
    start = parse_instant(starts_at, "starts_at")
    end = parse_instant(ends_at, "ends_at")
    if start.second or start.microsecond or end.second or end.microsecond:
        raise errors.ValidationError(
            "curtailment bounds must fall on whole minutes", code="window_not_aligned"
        )
    minutes = int((end - start).total_seconds()) // 60
    if minutes <= 0:
        raise errors.ValidationError("ends_at must follow starts_at", code="bad_window")
    if minutes > MAX_DURATION_MINUTES:
        raise errors.ValidationError(
            "a curtailment instruction may span at most 7 days", code="window_too_long"
        )
    require_non_negative(instructed_limit_w, "instructed_limit")
    require_non_negative(solar_available_wh, "solar_available")
    require_non_negative(wind_available_wh, "wind_available")
    note = validate.optional_text(note, "note")
    start_stamp, end_stamp = format_instant(start), format_instant(end)
    with store.transaction():
        plant = hybrid.require_active_plant(store, plant_code)
        if instructed_limit_w > int(plant["interconnection_limit_w"]):
            raise errors.ValidationError(
                f"instructed limit {instructed_limit_w} W exceeds plant"
                f" {plant_code} interconnection limit"
                f" {plant['interconnection_limit_w']} W; that is not a curtailment",
                code="instructed_exceeds_limit",
            )
        capacity = hybrid.active_capacity(store, plant["id"])
        for technology, available in (
            ("solar", solar_available_wh),
            ("wind", wind_available_wh),
        ):
            nameplate = int(capacity[f"{technology}_w"])
            if available * 60 > nameplate * minutes:
                raise errors.ValidationError(
                    f"{technology} available {available} Wh exceeds active"
                    f" {technology} nameplate {nameplate} W over {minutes} minutes",
                    code="energy_exceeds_nameplate",
                )
        overlap = store.fetch_one(
            "SELECT code FROM hyb_curtailments WHERE plant_id = ?"
            " AND status != 'void' AND starts_at < ? AND ends_at > ?"
            " ORDER BY code LIMIT 1",
            (plant["id"], end_stamp, start_stamp),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"plant {plant_code} already has curtailment {overlap['code']}"
                " overlapping this window",
                code="curtailment_overlap",
            )
        return create_row(
            store,
            actor,
            table="hyb_curtailments",
            label="hybrid curtailment",
            values={
                "code": code,
                "plant_id": plant["id"],
                "starts_at": start_stamp,
                "ends_at": end_stamp,
                "instructed_limit_w": instructed_limit_w,
                "reason": reason,
                "solar_available_wh": solar_available_wh,
                "wind_available_wh": wind_available_wh,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="hybcurtail.add",
            entity="hyb_curtailment",
            detail=f"{reason} {start_stamp}..{end_stamp} on {plant_code}",
            present_row=lambda s, c: get_curtailment(s, c),
        )


def set_curtailment_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    return verified_status(
        store,
        actor,
        code,
        status,
        on,
        table="hyb_curtailments",
        label="hybrid curtailment",
        lookup=curtailment_row,
        get_one=get_curtailment,
        anchor_column="starts_at",
        audit_action="hybcurtail.status",
        entity_name="hyb_curtailment",
    )
