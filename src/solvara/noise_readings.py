"""Noise readings: measured versus modelled, and exceedances.

A reading records a measured level, a modelled level, or both, in
exact tenths of a dB(A), at a receptor and instant. The time-of-day
period is derived from the instant, never supplied, and the active
limit covering that receptor, period and day is snapshotted onto the
reading with its tonal penalty: superseding a limit later cannot
rewrite what a past reading was judged against. A reading with no
active limit to judge it against is refused rather than stored
unassessed.

The assessed level is the measured level when present (measurement
beats model), else the modelled level, plus the tonal penalty. An
assessed level above the limit opens an exceedance, which moves
open -> acknowledged -> mitigated -> closed, or is waived. Mitigation
requires a completed mitigation action linked to the reading;
closing and waiving are second-person decisions. Readings themselves
are validated (or invalidated) by a second person before any
exceedance action can be taken on them.
"""

from __future__ import annotations

from solvara import entity, errors, noise, noise_limits, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day, parse_instant
from solvara.units import format_milliunits, format_tenths

READING_STATUSES = ("recorded", "validated", "invalidated")
EXCEEDANCE_STATUSES = ("compliant", "open", "acknowledged", "mitigated", "closed", "waived")
EXCEEDANCE_ACTIONS = ("acknowledge", "mitigate", "close", "waive")

READING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("validated", "invalidated"),
    "validated": ("invalidated",),
    "invalidated": (),
}
# action -> (allowed from, target)
_EXCEEDANCE_MOVES: dict[str, tuple[tuple[str, ...], str]] = {
    "acknowledge": (("open",), "acknowledged"),
    "mitigate": (("acknowledged",), "mitigated"),
    "close": (("mitigated",), "closed"),
    "waive": (("open", "acknowledged"), "waived"),
}

_SELECT = (
    "SELECT noise_readings.*, noise_receptors.code AS receptor_code,"
    " sites.code AS site_code, noise_limits.code AS limit_code"
    " FROM noise_readings"
    " JOIN noise_receptors ON noise_receptors.id = noise_readings.receptor_id"
    " JOIN sites ON sites.id = noise_receptors.site_id"
    " JOIN noise_limits ON noise_limits.id = noise_readings.limit_id"
)
_SPEC: entity.Spec = (
    "code",
    ("receptor", "receptor_code"),
    ("site", "site_code"),
    ("limit", "limit_code"),
    "measured_at",
    "period",
    "measured_tenths",
    entity.tenths_field("measured_dba", "measured_tenths", optional=True),
    "modelled_tenths",
    entity.tenths_field("modelled_dba", "modelled_tenths", optional=True),
    "limit_tenths",
    entity.tenths_field("limit_dba", "limit_tenths"),
    "penalty_tenths",
    entity.tenths_field("penalty_dba", "penalty_tenths"),
    "wind_speed_milli",
    entity.milli_field("wind_speed_ms", "wind_speed_milli", optional=True),
    "wind_bearing_tenths",
    entity.tenths_field("wind_bearing_deg", "wind_bearing_tenths", optional=True),
    "status",
    "exceedance_status",
    "created_by",
    "validated_by",
    "validated_on",
    "exceedance_by",
    "exceedance_on",
    *entity.SPEC_TAIL,
)
reading_row = entity.row_lookup(_SELECT, "noise_readings", "noise reading")


def assessed_tenths(row: Row) -> int:
    """Assessed level: measured beats modelled, plus tonal penalty."""
    base = row["measured_tenths"] if row["measured_tenths"] is not None else row["modelled_tenths"]
    return int(base) + int(row["penalty_tenths"])


def margin_tenths(row: Row) -> int:
    """Assessed minus limit; positive is an exceedance, in tenths."""
    return assessed_tenths(row) - int(row["limit_tenths"])


def present_reading(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    assessed = assessed_tenths(row)
    margin = margin_tenths(row)
    presented["assessed_tenths"] = assessed
    presented["assessed_dba"] = format_tenths(assessed)
    presented["margin_tenths"] = margin
    presented["margin_dba"] = format_tenths(margin)
    presented["is_exceedance"] = margin > 0
    presented["basis"] = "measured" if row["measured_tenths"] is not None else "modelled"
    if row["measured_tenths"] is not None and row["modelled_tenths"] is not None:
        bias = int(row["measured_tenths"]) - int(row["modelled_tenths"])
        presented["model_bias_tenths"] = bias
        presented["model_bias_dba"] = format_tenths(bias)
    else:
        presented["model_bias_tenths"] = None
        presented["model_bias_dba"] = None
    return presented


get_reading = entity.derived_presenter(reading_row, present_reading)

list_readings = entity.presenting_lister(
    "list_readings",
    _SELECT,
    _SPEC,
    "noise_readings.measured_at, noise_readings.code",
    (
        ("receptor_code", "noise_receptors.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "noise_readings.status", validate.choice_filter(READING_STATUSES, "status")),
        ("period", "noise_readings.period", validate.choice_filter(noise.PERIODS, "period")),
        (
            "exceedance_status",
            "noise_readings.exceedance_status",
            validate.choice_filter(EXCEEDANCE_STATUSES, "exceedance_status"),
        ),
    ),
    get_reading,
)


def add_reading(
    store: Store,
    actor: str,
    *,
    code: str,
    receptor_code: str,
    measured_at: str,
    measured_tenths: int | None = None,
    modelled_tenths: int | None = None,
    wind_speed_milli: int | None = None,
    wind_bearing_tenths: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    if measured_tenths is None and modelled_tenths is None:
        raise errors.ValidationError(
            "a reading needs a measured level, a modelled level, or both",
            code="level_required",
        )
    for value, field in ((measured_tenths, "measured_dba"), (modelled_tenths, "modelled_dba")):
        if value is not None and not 0 <= value <= 1200:
            raise errors.ValidationError(
                f"{field} must be 0..120.0 dB(A): {format_tenths(value)}",
                code="level_out_of_range",
            )
    if wind_speed_milli is not None and not 0 <= wind_speed_milli <= 60_000:
        raise errors.ValidationError(
            f"wind_speed must be 0..60 m/s: {format_milliunits(wind_speed_milli)}",
            code="wind_speed_out_of_range",
        )
    if wind_bearing_tenths is not None:
        noise.compass_point(wind_bearing_tenths)
    moment = parse_instant(measured_at, "measured_at")
    stamp = format_instant(moment)
    period = noise.period_for_hour(moment.hour)
    note = validate.optional_text(note, "note")
    with store.transaction():
        receptor = noise.require_live_receptor(store, receptor_code)
        limit = noise_limits.active_limit_for(store, receptor["id"], period, stamp[:10])
        if limit is None:
            raise errors.ConflictError(
                f"no active {period} noise limit covers receptor {receptor_code}"
                f" on {stamp[:10]}; approve a limit before recording readings",
                code="no_active_limit",
            )
        duplicate = store.fetch_one(
            "SELECT code FROM noise_readings WHERE receptor_id = ?"
            " AND measured_at = ? AND status != 'invalidated'"
            " ORDER BY code LIMIT 1",
            (receptor["id"], stamp),
        )
        if duplicate is not None:
            raise errors.ConflictError(
                f"receptor {receptor_code} already has reading {duplicate['code']}"
                f" at {stamp}; invalidate it before re-recording the instant",
                code="duplicate_reading_instant",
            )
        base = measured_tenths if measured_tenths is not None else modelled_tenths
        assessed = int(base or 0) + int(limit["tonal_penalty_tenths"])
        exceedance = "open" if assessed > int(limit["limit_tenths"]) else "compliant"
        return entity.create_row(
            store,
            actor,
            table="noise_readings",
            label="noise reading",
            values={
                "code": code,
                "receptor_id": receptor["id"],
                "limit_id": limit["id"],
                "measured_at": stamp,
                "period": period,
                "measured_tenths": measured_tenths,
                "modelled_tenths": modelled_tenths,
                "limit_tenths": limit["limit_tenths"],
                "penalty_tenths": limit["tonal_penalty_tenths"],
                "wind_speed_milli": wind_speed_milli,
                "wind_bearing_tenths": wind_bearing_tenths,
                "status": "recorded",
                "exceedance_status": exceedance,
                "created_by": actor,
                "note": note,
            },
            audit_action="noise.reading_add",
            entity="noise_reading",
            detail=(
                f"{period} assessed {format_tenths(assessed)} dB(A) against"
                f" {format_tenths(int(limit['limit_tenths']))} at {receptor_code}"
                f" ({exceedance})"
            ),
            present_row=lambda s, c: get_reading(s, c),
        )


def set_reading_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """recorded -> validated/invalidated by a second person."""
    target = validate.require_choice(status, READING_STATUSES, "status")
    day = parse_day(on, "validated_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = reading_row(store, code)
        entity.check_transition(
            "noise reading", code, str(row["status"]), target, READING_TRANSITIONS
        )
        entity.require_second_person(
            row["created_by"],
            actor,
            f"noise reading {code} was recorded by {actor};" " a second person must validate it",
        )
        if day < str(row["measured_at"])[:10]:
            raise errors.ValidationError(
                f"validated_on {day} precedes the reading on {str(row['measured_at'])[:10]}",
                code="validated_before_reading",
            )
        if target == "invalidated" and row["exceedance_status"] in (
            "acknowledged",
            "mitigated",
            "closed",
            "waived",
        ):
            raise errors.ConflictError(
                f"noise reading {code} exceedance is already"
                f" {row['exceedance_status']}; it cannot be invalidated now",
                code="exceedance_in_progress",
            )
        entity.apply_status_change(
            store,
            actor,
            table="noise_readings",
            label="noise reading",
            row=row,
            target=target,
            transitions=READING_TRANSITIONS,
            audit_action="noise.reading_status",
            entity="noise_reading",
            extra={"validated_by": actor, "validated_on": day},
        )
        return get_reading(store, code)


def set_exceedance(
    store: Store, actor: str, code: str, action: str, *, on: str | None = None
) -> Payload:
    """Move an exceedance: acknowledge, mitigate, close or waive.

    The reading must be validated first. Mitigation needs a completed
    or verified mitigation action linked to the reading; closing is a
    second person to whoever mitigated, waiving a second person to
    whoever recorded the reading.
    """
    action = validate.require_choice(action, EXCEEDANCE_ACTIONS, "action")
    allowed_from, target = _EXCEEDANCE_MOVES[action]
    day = parse_day(on, "exceedance_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = reading_row(store, code)
        current = str(row["exceedance_status"])
        if current == "compliant":
            raise errors.ConflictError(
                f"noise reading {code} is compliant; there is no exceedance to {action}",
                code="no_exceedance",
            )
        if current not in allowed_from:
            raise errors.ConflictError(
                f"exceedance on {code} is {current} and cannot be {target}",
                code="bad_transition",
            )
        if row["status"] != "validated":
            raise errors.ConflictError(
                f"noise reading {code} is {row['status']}; validate it before"
                " exceedance actions",
                code="reading_not_validated",
            )
        if day < str(row["measured_at"])[:10]:
            raise errors.ValidationError(
                f"exceedance_on {day} precedes the reading on {str(row['measured_at'])[:10]}",
                code="exceedance_before_reading",
            )
        previous_on = row["exceedance_on"]
        if previous_on is not None and day < str(previous_on):
            raise errors.ValidationError(
                f"exceedance_on {day} precedes the previous exceedance step on {previous_on}",
                code="exceedance_out_of_order",
            )
        if action == "mitigate":
            done = store.fetch_one(
                "SELECT code FROM mitigation_actions WHERE reading_id = ?"
                " AND status IN ('completed','verified') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if done is None:
                raise errors.ConflictError(
                    f"exceedance on {code} has no completed mitigation action;"
                    " complete one before marking it mitigated",
                    code="mitigation_incomplete",
                )
        if action == "close":
            entity.require_second_person(
                row["exceedance_by"],
                actor,
                f"exceedance on {code} was mitigated by {actor};" " a second person must close it",
            )
        if action == "waive":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"noise reading {code} was recorded by {actor};"
                " a second person must waive its exceedance",
            )
        entity.update_row(
            store,
            "noise_readings",
            row["id"],
            {"exceedance_status": target, "exceedance_by": actor, "exceedance_on": day},
        )
        store.audit(
            actor,
            "noise.exceedance",
            "noise_reading",
            code,
            f"{current}->{target} margin {format_tenths(margin_tenths(row))} dB(A)",
        )
        return get_reading(store, code)
