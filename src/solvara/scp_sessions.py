"""Parking sessions: one stay in one bay under the canopy.

A session names the bay, the vehicle kind, the day, how long it
stayed, the energy charged, how much of that energy the canopy
itself supplied and the fee. The figures must agree: only an EV
bay charges, charged energy stays inside charger rating over the
stay, the solar share never exceeds the energy charged nor what
the canopy could generate over the stay at nameplate, a vehicle
fits the bay kind it parked in, and a stay lasts at most a week
before it is storage, not parking. Sessions confirm second-
person, dated no earlier than the stay; confirmed sessions are
the occupancy and revenue record, so they never void.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import scp_bays as bays
from solvara import scp_canopies as canopies
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

VEHICLE_KINDS = ("car", "van", "truck", "motorcycle", "bicycle")
SESSION_STATUSES = ("recorded", "confirmed", "void")
SESSION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("confirmed", "void"),
    "confirmed": (),
    "void": (),
}
MAX_STAY_MILLI_HOURS = 7 * 24_000
# Which bay kinds each vehicle may occupy.
ALLOWED_BAYS = {
    "car": ("standard", "accessible", "ev", "family"),
    "van": ("standard", "accessible", "ev", "family", "loading"),
    "truck": ("loading",),
    "motorcycle": ("standard", "ev"),
    "bicycle": ("standard",),
}

_SELECT = (
    "SELECT scp_sessions.*, scp_bays.code AS bay_code,"
    " scp_bays.kind AS bay_kind,"
    " scp_bays.charger_power_w AS charger_power_w,"
    " scp_canopies.code AS canopy_code,"
    " scp_canopies.capacity_w AS canopy_capacity_w,"
    " scp_canopies.commissioned_on AS canopy_commissioned_on"
    " FROM scp_sessions"
    " JOIN scp_bays ON scp_bays.id = scp_sessions.bay_id"
    " JOIN scp_canopies ON scp_canopies.id = scp_bays.canopy_id"
)
_SPEC: entity.Spec = (
    "code",
    ("bay", "bay_code"),
    ("canopy", "canopy_code"),
    "vehicle_kind",
    "occurred_on",
    "duration_milli_hours",
    entity.milli_field("duration_hours", "duration_milli_hours"),
    "energy_wh",
    entity.kwh_field("energy_kwh", "energy_wh"),
    "solar_wh",
    entity.kwh_field("solar_kwh", "solar_wh"),
    "fee_cents",
    entity.cents_field("fee", "fee_cents"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
session_row = entity.row_lookup(_SELECT, "scp_sessions", "parking session", "scp_session_not_found")


def present_session(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    energy = int(row["energy_wh"])
    duration = int(row["duration_milli_hours"])
    presented["solar_share_bp"] = ratio_bp(int(row["solar_wh"]), energy)
    presented["grid_wh"] = energy - int(row["solar_wh"])
    presented["avg_charge_w"] = half_up_div(energy * 1000, duration) if energy else 0
    presented["fee_per_hour_cents"] = half_up_div(int(row["fee_cents"]) * 1000, duration)
    return presented


get_session = entity.derived_presenter(session_row, present_session)
list_sessions = entity.presenting_lister(
    "list_sessions",
    _SELECT,
    _SPEC,
    "scp_sessions.occurred_on, scp_sessions.code",
    (
        ("bay_code", "scp_bays.code", validate.optional_code),
        ("canopy_code", "scp_canopies.code", validate.optional_code),
        ("status", "scp_sessions.status", validate.choice_filter(SESSION_STATUSES, "status")),
        (
            "vehicle_kind",
            "scp_sessions.vehicle_kind",
            validate.choice_filter(VEHICLE_KINDS, "vehicle_kind"),
        ),
    ),
    get_session,
)


def _check_energy(
    *,
    bay: Row,
    canopy: Row,
    duration_milli_hours: int,
    energy_wh: int,
    solar_wh: int,
) -> None:
    if bay["kind"] != "ev" and energy_wh:
        raise errors.ValidationError(
            "only an EV bay charges a vehicle", code="scp_energy_on_plain_bay"
        )
    if solar_wh > energy_wh:
        raise errors.ValidationError(
            "solar share exceeds the energy charged", code="scp_solar_above_energy"
        )
    if energy_wh * 1000 > int(bay["charger_power_w"]) * duration_milli_hours:
        raise errors.ValidationError(
            "charged energy exceeds charger rating over the stay",
            code="scp_energy_above_charger",
        )
    if solar_wh * 1000 > int(canopy["capacity_w"]) * duration_milli_hours:
        raise errors.ValidationError(
            "solar share exceeds canopy nameplate over the stay",
            code="scp_solar_above_canopy",
        )


def add_session(
    store: Store,
    actor: str,
    *,
    code: str,
    bay_code: str,
    vehicle_kind: str,
    occurred_on: str,
    duration_milli_hours: int,
    energy_wh: int = 0,
    solar_wh: int = 0,
    fee_cents: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    vehicle_kind = validate.require_choice(vehicle_kind, VEHICLE_KINDS, "vehicle_kind")
    occurred = parse_day(occurred_on, "occurred_on").isoformat()
    require_positive(duration_milli_hours, "duration")
    if duration_milli_hours > MAX_STAY_MILLI_HOURS:
        raise errors.ValidationError(
            "a parking stay lasts at most a week", code="scp_stay_too_long"
        )
    require_non_negative(energy_wh, "energy")
    require_non_negative(solar_wh, "solar")
    require_non_negative(fee_cents, "fee")
    note = validate.optional_text(note, "note")
    with store.transaction():
        bay = bays.require_available_bay(store, bay_code)
        canopy = canopies.require_active_canopy(store, str(bay["canopy_code"]))
        if bay["kind"] not in ALLOWED_BAYS[vehicle_kind]:
            raise errors.ValidationError(
                f"a {vehicle_kind} does not park in a {bay['kind']} bay",
                code="scp_vehicle_bay_mismatch",
            )
        commissioned = canopy["commissioned_on"]
        if commissioned is not None and occurred < str(commissioned):
            raise errors.ValidationError(
                "occurred_on precedes the canopy commissioned_on date",
                code="scp_session_before_commissioning",
            )
        _check_energy(
            bay=bay,
            canopy=canopy,
            duration_milli_hours=duration_milli_hours,
            energy_wh=energy_wh,
            solar_wh=solar_wh,
        )
        return entity.create_row(
            store,
            actor,
            table="scp_sessions",
            label="parking session",
            values={
                "code": code,
                "bay_id": bay["id"],
                "vehicle_kind": vehicle_kind,
                "occurred_on": occurred,
                "duration_milli_hours": duration_milli_hours,
                "energy_wh": energy_wh,
                "solar_wh": solar_wh,
                "fee_cents": fee_cents,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="scpsession.add",
            entity="scp_session",
            detail=f"{bay_code} {vehicle_kind} {energy_wh}Wh fee {fee_cents}c",
            present_row=lambda s, c: get_session(s, c),
        )


def set_session_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SESSION_STATUSES, "status")
    day = day_or_today(on, "confirmed_on")
    with store.transaction():
        row = session_row(store, code)
        entity.check_transition(
            "parking session", code, str(row["status"]), target, SESSION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.second_person(
                row, "created_by", actor, "parking session", code, "recorded", "confirm it"
            )
            if day < str(row["occurred_on"]):
                raise errors.ValidationError(
                    f"confirmed_on {day} precedes occurred_on {row['occurred_on']}",
                    code="scp_confirmed_before_session",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="scp_sessions",
            label="parking session",
            row=row,
            target=target,
            transitions=SESSION_TRANSITIONS,
            audit_action="scpsession.status",
            entity="scp_session",
            extra=extra,
        )
        return get_session(store, code)
