"""Standing heat-loss audits on a thermal storage unit.

One row is one hold test: the unit is charged to a stated
stored heat, held idle for a stated number of hours, and the
heat remaining is measured, with ambient and shell surface
temperatures recorded beside it. Stored heat may not exceed
nameplate capacity, remaining heat may not exceed what the
hold started with, and the shell cannot read colder than the
air around it or hotter than the medium envelope. Loss, loss
share and loss per day are derived from the hold, never
typed; an audit whose daily loss passes the unit cap is
evidence for the unit report, not refused here, because a
leaking store is exactly what the audit exists to prove. One
live audit per unit and day; verification is second-person,
dated no earlier than the audit.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import gtes_units as units
from solvara.entity_decisions import dated_status_setter
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

AUDIT_STATUSES = ("recorded", "verified", "void")
AUDIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": (),
    "void": (),
}
MAX_HOLD_HOURS_MILLI = 720_000

_SELECT = (
    "SELECT gtes_audits.*, gtes_units.code AS unit_code,"
    " gtes_units.status AS unit_status,"
    " gtes_units.capacity_wh AS capacity_wh,"
    " gtes_units.heat_loss_cap_bp AS heat_loss_cap_bp,"
    " sites.code AS site_code FROM gtes_audits"
    " JOIN gtes_units ON gtes_units.id = gtes_audits.unit_id"
    " JOIN sites ON sites.id = gtes_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "audit_on",
    "hold_hours_milli",
    entity.milli_field("hold_hours", "hold_hours_milli"),
    "start_wh",
    entity.kwh_field("start_kwh", "start_wh"),
    "end_wh",
    entity.kwh_field("end_kwh", "end_wh"),
    "ambient_temp_c",
    "surface_temp_c",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
audit_row = entity.row_lookup(_SELECT, "gtes_audits", "heat-loss audit", "gtes_audit_not_found")


def present_audit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    loss = int(row["start_wh"]) - int(row["end_wh"])
    per_day = units.heat_loss_bp_per_day(row)
    presented["loss_wh"] = loss
    presented["loss_bp"] = ratio_bp(loss, int(row["start_wh"]))
    presented["loss_bp_per_day"] = per_day
    presented["within_cap"] = per_day <= int(row["heat_loss_cap_bp"])
    presented["unit_status"] = row["unit_status"]
    return presented


get_audit = entity.derived_presenter(audit_row, present_audit)
list_audits = entity.presenting_lister(
    "list_audits",
    _SELECT,
    _SPEC,
    "gtes_audits.audit_on, gtes_audits.code",
    (
        ("unit_code", "gtes_units.code", validate.optional_code),
        ("status", "gtes_audits.status", validate.choice_filter(AUDIT_STATUSES, "status")),
    ),
    get_audit,
)


def add_audit(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    audit_on: str,
    hold_hours_milli: int,
    start_wh: int,
    end_wh: int,
    ambient_temp_c: int,
    surface_temp_c: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    audit_day = parse_day(audit_on, "audit_on").isoformat()
    if not 1000 <= hold_hours_milli <= MAX_HOLD_HOURS_MILLI:
        raise errors.ValidationError(
            "hold must be between 1 and 720 hours", code="gtes_hold_out_of_range"
        )
    require_positive(start_wh, "start")
    require_non_negative(end_wh, "end")
    if end_wh > start_wh:
        raise errors.ValidationError(
            "remaining heat exceeds the heat the hold started with",
            code="gtes_audit_end_above_start",
        )
    if not -20 <= ambient_temp_c <= 60:
        raise errors.ValidationError(
            "ambient temperature must be between -20 and 60 C",
            code="gtes_ambient_temp_out_of_range",
        )
    if surface_temp_c < ambient_temp_c:
        raise errors.ValidationError(
            "shell surface reads colder than ambient air",
            code="gtes_surface_below_ambient",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_open_unit(store, unit_code)
        if audit_day < str(unit["starts_on"]):
            raise errors.ValidationError(
                f"audit_on {audit_day} precedes unit starts_on {unit['starts_on']}",
                code="gtes_audit_before_unit_start",
            )
        if start_wh > int(unit["capacity_wh"]):
            raise errors.ConflictError(
                f"stored heat exceeds nameplate capacity of {unit_code}",
                code="gtes_audit_above_capacity",
            )
        if surface_temp_c > int(unit["hot_temp_c"]):
            raise errors.ValidationError(
                "shell surface passes the hot envelope of the medium",
                code="gtes_surface_above_envelope",
            )
        clash = store.fetch_one(
            "SELECT code FROM gtes_audits WHERE unit_id = ?"
            " AND audit_on = ? AND status <> 'void' ORDER BY code LIMIT 1",
            (unit["id"], audit_day),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"audit {clash['code']} already covers {unit_code} on {audit_day}",
                code="gtes_audit_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="gtes_audits",
            label="heat-loss audit",
            values={
                "code": code,
                "unit_id": unit["id"],
                "audit_on": audit_day,
                "hold_hours_milli": hold_hours_milli,
                "start_wh": start_wh,
                "end_wh": end_wh,
                "ambient_temp_c": ambient_temp_c,
                "surface_temp_c": surface_temp_c,
                "status": "recorded",
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="gtesaudit.add",
            entity="gtes_audit",
            detail=f"{unit_code} {audit_day} hold {hold_hours_milli}mh",
            present_row=lambda s, c: get_audit(s, c),
        )


_AUDIT_DECISION = entity.DatedDecision(
    anchor_column="audit_on",
    audit_action="gtesaudit.status",
    before_code="gtes_audit_verified_before_audit",
    by_column="verified_by",
    date_label="verified_on",
    decisive="verified",
    entity="gtes_audit",
    label="heat-loss audit",
    message="heat-loss audit {code} was recorded by {actor}; a second person must verify it",
    on_column="verified_on",
    table="gtes_audits",
    transitions=AUDIT_TRANSITIONS,
)
set_audit_status = dated_status_setter(
    AUDIT_STATUSES, lookup=audit_row, get_one=get_audit, decision=_AUDIT_DECISION
)
