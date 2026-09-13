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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, noise, noise_limits, validate
from solvara.entity_lifecycle import update_row
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_or_today, format_instant, parse_instant
from solvara.units import format_milliunits, format_tenths

from solvara.noise_readings_records import (
    READING_STATUSES as READING_STATUSES,
    EXCEEDANCE_STATUSES as EXCEEDANCE_STATUSES,
    EXCEEDANCE_ACTIONS as EXCEEDANCE_ACTIONS,
    READING_TRANSITIONS as READING_TRANSITIONS,
    _EXCEEDANCE_MOVES as _EXCEEDANCE_MOVES,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    reading_row as reading_row,
    assessed_tenths as assessed_tenths,
    margin_tenths as margin_tenths,
    present_reading as present_reading,
    get_reading as get_reading,
    list_readings as list_readings,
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
    day = day_or_today(on, "validated_on")
    with store.transaction():
        row = reading_row(store, code)
        entity.check_transition(
            "noise reading", code, str(row["status"]), target, READING_TRANSITIONS
        )
        entity.second_person(
            row, "created_by", actor, "noise reading", code, "recorded", "validate it"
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
    day = day_or_today(on, "exceedance_on")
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
            entity.second_person(
                row, "exceedance_by", actor, "exceedance on", code, "mitigated", "close it"
            )
        if action == "waive":
            entity.second_person(
                row, "created_by", actor, "noise reading", code, "recorded", "waive its exceedance"
            )
        update_row(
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
