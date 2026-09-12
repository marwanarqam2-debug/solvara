"""Grid thermal storage units: the envelope itself.

A unit is one molten-salt tank pair or sensible-heat store
(rock bed, concrete block, ceramic brick) charged from surplus
generation and discharged back to the grid. It fixes what every
charge/discharge cycle, heat-loss audit, insulation check and
capacity test is judged against: medium, nameplate capacity,
charge and discharge rates, the hot/cold temperature envelope,
the standing heat-loss cap per day and the round-trip target.
Nameplate duration at either rate must sit between two and two
hundred hours, so a unit cannot claim grid-scale capacity
behind a trickle rate or a power rating it empties in minutes.
Approval is second-person and needs a permit reference; going
operating needs the latest decided insulation check passed;
retiring needs no unverified cycle, audit or capacity test and
no undecided insulation check. Verified throughput, round-trip
efficiency, latest heat loss and tested capacity are derived
from child rows, never typed. Distinct from LDES contracts,
district-heat stores and CSP salt loops.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, sites, validate
from solvara.entity_decisions import require_reference
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_positive

from solvara.gtes_units_records import (
    MEDIA as MEDIA,
    UNIT_STATUSES as UNIT_STATUSES,
    UNIT_TRANSITIONS as UNIT_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    MIN_DURATION_HOURS as MIN_DURATION_HOURS,
    MAX_DURATION_HOURS as MAX_DURATION_HOURS,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    unit_row as unit_row,
    child_totals as child_totals,
    latest_verified_audit as latest_verified_audit,
    latest_verified_test as latest_verified_test,
    latest_decided_check as latest_decided_check,
    heat_loss_bp_per_day as heat_loss_bp_per_day,
    present_unit as present_unit,
)


get_unit = entity.derived_presenter(unit_row, present_unit)
list_units = entity.presenting_lister(
    "list_units",
    _SELECT,
    _SPEC,
    "gtes_units.starts_on, gtes_units.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("medium", "gtes_units.medium", validate.choice_filter(MEDIA, "medium")),
        ("status", "gtes_units.status", validate.choice_filter(UNIT_STATUSES, "status")),
    ),
    get_unit,
)


def require_open_unit(store: Store, code: str) -> Row:
    """Unit row for a child record; retired units take none."""
    row = unit_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"thermal storage unit {code} is {row['status']}", code="gtes_unit_closed"
        )
    return row


def require_operating_unit(store: Store, code: str) -> Row:
    row = unit_row(store, code)
    if row["status"] != "operating":
        raise errors.ConflictError(
            f"thermal storage unit {code} is {row['status']}, not operating",
            code="gtes_unit_not_operating",
        )
    return row


def _check_duration(capacity_wh: int, rate_w: int, label: str) -> None:
    if capacity_wh < rate_w * MIN_DURATION_HOURS:
        raise errors.ValidationError(
            f"{label} duration is under {MIN_DURATION_HOURS} hours at nameplate rate",
            code="gtes_duration_too_short",
        )
    if capacity_wh > rate_w * MAX_DURATION_HOURS:
        raise errors.ValidationError(
            f"{label} duration exceeds {MAX_DURATION_HOURS} hours at nameplate rate",
            code="gtes_duration_too_long",
        )


def add_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    medium: str,
    capacity_wh: int,
    charge_rate_w: int,
    discharge_rate_w: int,
    hot_temp_c: int,
    cold_temp_c: int,
    heat_loss_cap_bp: int,
    roundtrip_target_bp: int,
    starts_on: str,
    permit_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    medium = validate.require_choice(medium, MEDIA, "medium")
    require_positive(capacity_wh, "capacity")
    require_positive(charge_rate_w, "charge_rate")
    require_positive(discharge_rate_w, "discharge_rate")
    _check_duration(capacity_wh, charge_rate_w, "charge")
    _check_duration(capacity_wh, discharge_rate_w, "discharge")
    if not 100 <= hot_temp_c <= 900:
        raise errors.ValidationError(
            "hot temperature must be between 100 and 900 C", code="gtes_hot_temp_out_of_range"
        )
    if not 0 <= cold_temp_c <= 400:
        raise errors.ValidationError(
            "cold temperature must be between 0 and 400 C", code="gtes_cold_temp_out_of_range"
        )
    if hot_temp_c - cold_temp_c < 50:
        raise errors.ValidationError(
            "temperature swing must be at least 50 C", code="gtes_temp_swing_too_small"
        )
    if not 1 <= heat_loss_cap_bp <= 500:
        raise errors.ValidationError(
            "heat-loss cap must be between 0.01% and 5% per day",
            code="gtes_heat_loss_cap_out_of_range",
        )
    if not 5000 <= roundtrip_target_bp <= 9900:
        raise errors.ValidationError(
            "round-trip target must be between 50% and 99%",
            code="gtes_roundtrip_target_out_of_range",
        )
    starts = parse_day(starts_on, "starts_on").isoformat()
    permit_ref = validate.optional_text(permit_ref, "permit_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="gtes_units",
            label="thermal storage unit",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "medium": medium,
                "status": "draft",
                "permit_ref": permit_ref,
                "capacity_wh": capacity_wh,
                "charge_rate_w": charge_rate_w,
                "discharge_rate_w": discharge_rate_w,
                "hot_temp_c": hot_temp_c,
                "cold_temp_c": cold_temp_c,
                "heat_loss_cap_bp": heat_loss_cap_bp,
                "roundtrip_target_bp": roundtrip_target_bp,
                "starts_on": starts,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="gtesunit.add",
            entity="gtes_unit",
            detail=f"{medium} {capacity_wh}Wh at {site_code}",
            present_row=lambda s, c: get_unit(s, c),
        )


def _retire_guard(store: Store, row: Row) -> None:
    blockers = (
        (
            "SELECT code FROM gtes_cycles WHERE unit_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified charge/discharge cycle",
            "gtes_cycles_unverified",
        ),
        (
            "SELECT code FROM gtes_audits WHERE unit_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified heat-loss audit",
            "gtes_audits_unverified",
        ),
        (
            "SELECT code FROM gtes_checks WHERE unit_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "undecided insulation check",
            "gtes_checks_undecided",
        ),
        (
            "SELECT code FROM gtes_tests WHERE unit_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified capacity test",
            "gtes_tests_unverified",
        ),
    )
    entity.require_no_blockers(store, row, "thermal storage unit", blockers)


def set_unit_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, UNIT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = unit_row(store, code)
        entity.check_transition(
            "thermal storage unit", code, str(row["status"]), target, UNIT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row, "created_by", actor, "thermal storage unit", code, "drafted", "approve it"
            )
            require_reference(row, "thermal storage unit", "permit_ref", "gtes_permit_ref_missing")
            extra = {"approved_by": actor, "approved_on": day}
        if target == "operating":
            sites.check_site_open(row["site_status"], row["site_code"])
            check = latest_decided_check(store, row["id"])
            if check is None or check["status"] != "passed":
                raise errors.ConflictError(
                    f"thermal storage unit {code} has no passed insulation check"
                    " as its latest decided check",
                    code="gtes_no_passed_insulation_check",
                )
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "thermal storage unit", code, "drafted", "retire it"
            )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes starts_on {row['starts_on']}",
                    code="gtes_retired_before_start",
                )
            _retire_guard(store, row)
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="gtes_units",
            label="thermal storage unit",
            row=row,
            target=target,
            transitions=UNIT_TRANSITIONS,
            audit_action="gtesunit.status",
            entity="gtes_unit",
            extra=extra,
        )
        return get_unit(store, code)
