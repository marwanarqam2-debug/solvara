"""Marine incidents, near misses, vessel fuel and emissions.

An incident at sea — collision, grounding, person overboard,
medical, fire, pollution, equipment failure, or a near miss that
hurt nobody — is reported against a vessel, investigated, given a
root cause, and closed second-person with a corrective action. A
critical incident may not skip investigation, a near miss carries
no lost time (that is what makes it a near miss), and a person
overboard involves at least one person. Open incidents block
vessel retirement, so safety paperwork cannot be orphaned.

Fuel logs record exact consumption per vessel per day by fuel kind,
with distance steamed and operating hours. Verification is
second-person and only verified logs count toward emissions
reporting. Carbon dioxide is derived from a stated tank-to-wake
factor per fuel in grams per litre, in exact grams — never stored,
so the factor table is the single source and reports cannot drift
from the logged quantities.
"""

from __future__ import annotations

from solvara import entity, errors, marine, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_day, parse_instant
from solvara.units import format_milliunits, half_up_div, require_non_negative, require_positive

INCIDENT_KINDS = (
    "collision",
    "grounding",
    "person_overboard",
    "medical",
    "fire",
    "pollution",
    "near_miss",
    "equipment_failure",
)
SEVERITIES = ("minor", "major", "critical")
INCIDENT_STATUSES = ("reported", "investigating", "root_cause", "closed")
INCIDENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating", "closed"),
    "investigating": ("root_cause",),
    "root_cause": ("closed",),
    "closed": (),
}
FUEL_KINDS = ("marine_diesel", "hvo", "methanol", "lng")
FUEL_STATUSES = ("recorded", "verified", "void")
# Tank-to-wake CO2 factors, grams per litre burned.
CO2_GRAMS_PER_LITRE: dict[str, int] = {
    "marine_diesel": 2680,
    "hvo": 2530,
    "methanol": 1375,
    "lng": 1620,
}

_INCIDENT_SELECT = (
    "SELECT marine_incidents.*, marine_vessels.code AS vessel_code,"
    " sites.code AS site_code FROM marine_incidents"
    " JOIN marine_vessels ON marine_vessels.id = marine_incidents.vessel_id"
    " JOIN sites ON sites.id = marine_incidents.site_id"
)
_INCIDENT_SPEC: entity.Spec = (
    "code",
    ("vessel", "vessel_code"),
    ("site", "site_code"),
    "incident_kind",
    "severity",
    "occurred_at",
    "description",
    "persons_involved",
    "lost_time_milli_hours",
    entity.milli_field("lost_time_hours", "lost_time_milli_hours"),
    "status",
    "root_cause",
    "corrective_action",
    "created_by",
    "closed_by",
    "closed_on",
    *entity.SPEC_TAIL,
)
incident_row = entity.row_lookup(_INCIDENT_SELECT, "marine_incidents", "marine incident")


def present_incident(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _INCIDENT_SPEC)
    presented["is_near_miss"] = row["incident_kind"] == "near_miss"
    presented["open"] = row["status"] != "closed"
    return presented


get_incident = entity.derived_presenter(incident_row, present_incident)

list_incidents = entity.presenting_lister(
    "list_incidents",
    _INCIDENT_SELECT,
    _INCIDENT_SPEC,
    "marine_incidents.occurred_at, marine_incidents.code",
    (
        ("vessel_code", "marine_vessels.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "marine_incidents.status", validate.choice_filter(INCIDENT_STATUSES, "status")),
        (
            "incident_kind",
            "marine_incidents.incident_kind",
            validate.choice_filter(INCIDENT_KINDS, "incident_kind"),
        ),
        ("severity", "marine_incidents.severity", validate.choice_filter(SEVERITIES, "severity")),
    ),
    get_incident,
)


def add_incident(
    store: Store,
    actor: str,
    *,
    code: str,
    vessel_code: str,
    incident_kind: str,
    severity: str,
    occurred_at: str,
    description: str,
    persons_involved: int = 0,
    lost_time_milli_hours: int = 0,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    incident_kind = validate.require_choice(incident_kind, INCIDENT_KINDS, "incident_kind")
    severity = validate.require_choice(severity, SEVERITIES, "severity")
    occurred = format_instant(parse_instant(occurred_at, "occurred_at"))
    description = validate.require_name(description, "description", max_len=500)
    require_non_negative(persons_involved, "persons_involved")
    require_non_negative(lost_time_milli_hours, "lost_time_hours")
    if incident_kind == "person_overboard" and persons_involved < 1:
        raise errors.ValidationError(
            "a person-overboard incident involves at least one person",
            code="persons_involved_required",
        )
    if incident_kind == "near_miss" and lost_time_milli_hours > 0:
        raise errors.ValidationError(
            "a near miss hurt nobody and lost no time; record lost time"
            " under the incident kind that actually occurred",
            code="near_miss_lost_time",
        )
    if incident_kind == "near_miss" and severity == "critical":
        raise errors.ValidationError(
            "a critical near miss is an incident; classify what happened",
            code="near_miss_critical",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        vessel = marine.require_live_vessel(store, vessel_code)
        return entity.create_row(
            store,
            actor,
            table="marine_incidents",
            label="marine incident",
            values={
                "code": code,
                "vessel_id": vessel["id"],
                "site_id": vessel["site_id"],
                "incident_kind": incident_kind,
                "severity": severity,
                "occurred_at": occurred,
                "description": description,
                "persons_involved": persons_involved,
                "lost_time_milli_hours": lost_time_milli_hours,
                "status": "reported",
                "created_by": actor,
                "note": note,
            },
            audit_action="marineincident.add",
            entity="marine_incident",
            detail=f"{severity} {incident_kind} on {vessel_code} at {occurred}",
            present_row=lambda s, c: get_incident(s, c),
        )


def set_incident_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    root_cause: str = "",
    corrective_action: str = "",
) -> Payload:
    """reported -> investigating -> root_cause -> closed.

    A minor/major incident may close directly from reported with
    both findings supplied; critical incidents must be investigated.
    Closure is always second-person.
    """
    target = validate.require_choice(status, INCIDENT_STATUSES, "status")
    day = parse_day(on, "closed_on").isoformat() if on else None
    root_cause = validate.optional_text(root_cause, "root_cause")
    corrective_action = validate.optional_text(corrective_action, "corrective_action")
    with store.transaction():
        row = incident_row(store, code)
        entity.check_transition(
            "marine incident", code, str(row["status"]), target, INCIDENT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "root_cause":
            if not root_cause:
                raise errors.ValidationError(
                    "moving to root_cause needs --root-cause",
                    code="root_cause_required",
                )
            extra = {"root_cause": root_cause}
        if target == "closed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"marine incident {code} was reported by {actor};" " a second person must close it",
            )
            if row["status"] == "reported" and row["severity"] == "critical":
                raise errors.ConflictError(
                    f"critical marine incident {code} must be investigated" " before it can close",
                    code="critical_needs_investigation",
                )
            cause = root_cause or str(row["root_cause"])
            action = corrective_action or str(row["corrective_action"])
            if not cause:
                raise errors.ValidationError(
                    "closing needs --root-cause", code="root_cause_required"
                )
            if not action:
                raise errors.ValidationError(
                    "closing needs --corrective-action",
                    code="corrective_action_required",
                )
            closed_on = day or str(row["occurred_at"])[:10]
            if closed_on < str(row["occurred_at"])[:10]:
                raise errors.ValidationError(
                    f"closed_on {closed_on} precedes occurred_at {row['occurred_at']}",
                    code="closed_before_occurred",
                )
            extra = {
                "root_cause": cause,
                "corrective_action": action,
                "closed_by": actor,
                "closed_on": closed_on,
            }
        entity.apply_status_change(
            store,
            actor,
            table="marine_incidents",
            label="marine incident",
            row=row,
            target=target,
            transitions=INCIDENT_TRANSITIONS,
            audit_action="marineincident.status",
            entity="marine_incident",
            extra=extra,
        )
        return get_incident(store, code)


_FUEL_SELECT = (
    "SELECT marine_fuel_logs.*, marine_vessels.code AS vessel_code,"
    " marine_vessels.fuel_capacity_milli_l AS fuel_capacity_milli_l,"
    " sites.code AS site_code FROM marine_fuel_logs"
    " JOIN marine_vessels ON marine_vessels.id = marine_fuel_logs.vessel_id"
    " JOIN sites ON sites.id = marine_vessels.site_id"
)
_FUEL_SPEC: entity.Spec = (
    "code",
    ("vessel", "vessel_code"),
    ("site", "site_code"),
    "recorded_on",
    "fuel_kind",
    "quantity_milli_l",
    entity.milli_field("quantity_l", "quantity_milli_l"),
    "distance_milli_nm",
    entity.milli_field("distance_nm", "distance_milli_nm"),
    "operating_milli_hours",
    entity.milli_field("operating_hours", "operating_milli_hours"),
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
fuel_row = entity.row_lookup(_FUEL_SELECT, "marine_fuel_logs", "fuel log")


def co2_grams(fuel_kind: str, quantity_milli_l: int) -> int:
    """Tank-to-wake CO2 in exact grams from milli-litres burned."""
    return half_up_div(quantity_milli_l * CO2_GRAMS_PER_LITRE[fuel_kind], 1000)


def present_fuel(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _FUEL_SPEC)
    grams = co2_grams(str(row["fuel_kind"]), int(row["quantity_milli_l"]))
    presented["co2_grams"] = grams
    presented["co2_kg"] = format_milliunits(grams)
    presented["co2_factor_g_per_l"] = CO2_GRAMS_PER_LITRE[str(row["fuel_kind"])]
    distance = int(row["distance_milli_nm"])
    presented["co2_grams_per_nm"] = half_up_div(grams * 1000, distance) if distance else None
    presented["fuel_milli_l_per_nm"] = (
        half_up_div(int(row["quantity_milli_l"]) * 1000, distance) if distance else None
    )
    presented["co2_grams_per_operating_hour"] = half_up_div(
        grams * 1000, int(row["operating_milli_hours"])
    )
    return presented


get_fuel = entity.derived_presenter(fuel_row, present_fuel)

list_fuel = entity.presenting_lister(
    "list_fuel",
    _FUEL_SELECT,
    _FUEL_SPEC,
    "marine_fuel_logs.recorded_on, marine_fuel_logs.code",
    (
        ("vessel_code", "marine_vessels.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "marine_fuel_logs.status", validate.choice_filter(FUEL_STATUSES, "status")),
        (
            "fuel_kind",
            "marine_fuel_logs.fuel_kind",
            validate.choice_filter(FUEL_KINDS, "fuel_kind"),
        ),
    ),
    get_fuel,
)


def add_fuel(
    store: Store,
    actor: str,
    *,
    code: str,
    vessel_code: str,
    recorded_on: str,
    fuel_kind: str,
    quantity_milli_l: int,
    distance_milli_nm: int,
    operating_milli_hours: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    recorded = parse_day(recorded_on, "recorded_on")
    fuel_kind = validate.require_choice(fuel_kind, FUEL_KINDS, "fuel_kind")
    require_positive(quantity_milli_l, "quantity_l")
    require_non_negative(distance_milli_nm, "distance_nm")
    require_positive(operating_milli_hours, "operating_hours")
    if operating_milli_hours > 24_000:
        raise errors.ValidationError(
            "operating_hours for one day may not exceed 24",
            code="operating_hours_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        vessel = marine.require_live_vessel(store, vessel_code)
        if quantity_milli_l > int(vessel["fuel_capacity_milli_l"]):
            raise errors.ValidationError(
                f"quantity_l exceeds vessel {vessel_code}'s tank capacity;"
                " a day's burn cannot exceed what the vessel carries",
                code="fuel_exceeds_capacity",
            )
        duplicate = store.fetch_one(
            "SELECT code FROM marine_fuel_logs"
            " WHERE vessel_id = ? AND recorded_on = ? AND fuel_kind = ?"
            " AND status != 'void' ORDER BY code LIMIT 1",
            (vessel["id"], recorded.isoformat(), fuel_kind),
        )
        if duplicate is not None:
            raise errors.ConflictError(
                f"fuel log {duplicate['code']} already covers vessel {vessel_code}"
                f" on {recorded} for {fuel_kind}",
                code="fuel_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="marine_fuel_logs",
            label="fuel log",
            values={
                "code": code,
                "vessel_id": vessel["id"],
                "recorded_on": recorded.isoformat(),
                "fuel_kind": fuel_kind,
                "quantity_milli_l": quantity_milli_l,
                "distance_milli_nm": distance_milli_nm,
                "operating_milli_hours": operating_milli_hours,
                "status": "recorded",
                "created_by": actor,
                "note": note,
            },
            audit_action="fuellog.add",
            entity="marine_fuel_log",
            detail=(
                f"{format_milliunits(quantity_milli_l)} l {fuel_kind}"
                f" on {vessel_code} {recorded}"
            ),
            present_row=lambda s, c: get_fuel(s, c),
        )


_FUEL_DECISION = entity.DatedDecision(
    anchor_column="recorded_on",
    audit_action="fuellog.status",
    before_code="verified_before_recorded",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="marine_fuel_log",
    label="fuel log",
    message="fuel log {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="marine_fuel_logs",
    transitions={"recorded": ("verified", "void"), "verified": (), "void": ()},
)


def set_fuel_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, FUEL_STATUSES, "status")
    return entity.second_person_dated_status(
        store,
        actor,
        lookup=fuel_row,
        get_one=get_fuel,
        code=code,
        target=target,
        on=on,
        decision=_FUEL_DECISION,
    )
