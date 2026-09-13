"""PV recycling plants: the recovery envelope itself.

A plant fixes what every dismantling line, intake batch,
recovery run and offtake certificate is judged against: the
site and permit it operates under, design intake per day, the
storage envelope a single batch may not exceed, the recovery
target verified runs must meet in aggregate, and the hazardous
cap no run may pass. Storage holds at least a day of design
intake. Approval is second-person and needs a permit reference
and operating dismantling capacity covering design intake, so
the plant is not a weighbridge waiting on lines it does not
have; going operating needs an operating line; retiring needs
every line stood down and no open batch, unverified run or
unconfirmed certificate. Line capacity, intake, verified
yields and certified mass are derived from child rows, never
typed. Distinct from battery recycling, second-life module
reuse and PV manufacturing registers.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, sites, validate
from solvara.entity_decisions import require_reference
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_positive

from solvara.pvre_plants_records import (
    PLANT_STATUSES as PLANT_STATUSES,
    PLANT_TRANSITIONS as PLANT_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    plant_row as plant_row,
    line_totals as line_totals,
    present_plant as present_plant,
)


get_plant = entity.derived_presenter(plant_row, present_plant)
list_plants = entity.presenting_lister(
    "list_plants",
    _SELECT,
    _SPEC,
    "pvre_plants.starts_on, pvre_plants.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "pvre_plants.status", validate.choice_filter(PLANT_STATUSES, "status")),
    ),
    get_plant,
)


def require_open_plant(store: Store, code: str) -> Row:
    """Plant row for a child record; retired plants take none."""
    row = plant_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"PV recycling plant {code} is {row['status']}", code="pvre_plant_closed"
        )
    return row


def add_plant(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    design_intake_g_day: int,
    storage_capacity_g: int,
    recovery_target_bp: int,
    hazardous_cap_bp: int,
    starts_on: str,
    permit_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(design_intake_g_day, "design_intake")
    require_positive(storage_capacity_g, "storage_capacity")
    if storage_capacity_g < design_intake_g_day:
        raise errors.ValidationError(
            "storage holds less than a day of design intake",
            code="pvre_storage_below_a_day",
        )
    if not 5000 <= recovery_target_bp <= 9900:
        raise errors.ValidationError(
            "recovery target must be between 50% and 99%",
            code="pvre_recovery_target_out_of_range",
        )
    if not 10 <= hazardous_cap_bp <= 1000:
        raise errors.ValidationError(
            "hazardous cap must be between 0.1% and 10%",
            code="pvre_hazardous_cap_out_of_range",
        )
    starts = parse_day(starts_on, "starts_on").isoformat()
    permit_ref = validate.optional_text(permit_ref, "permit_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="pvre_plants",
            label="PV recycling plant",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "status": "draft",
                "permit_ref": permit_ref,
                "design_intake_g_day": design_intake_g_day,
                "storage_capacity_g": storage_capacity_g,
                "recovery_target_bp": recovery_target_bp,
                "hazardous_cap_bp": hazardous_cap_bp,
                "starts_on": starts,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="pvreplant.add",
            entity="pvre_plant",
            detail=f"{site_code} intake {design_intake_g_day}g/day",
            present_row=lambda s, c: get_plant(s, c),
        )


def _approval_guard(store: Store, row: Row) -> None:
    require_reference(row, "PV recycling plant", "permit_ref", "pvre_permit_ref_missing")
    lines = line_totals(store, row["id"])
    if int(lines["operating_capacity_g_day"]) < int(row["design_intake_g_day"]):
        raise errors.ConflictError(
            f"PV recycling plant {row['code']} operating line capacity"
            f" {lines['operating_capacity_g_day']}g/day covers less"
            " than design intake",
            code="pvre_line_capacity_too_small",
        )


def _retire_guard(store: Store, row: Row) -> None:
    blockers = (
        (
            "SELECT code FROM pvre_lines WHERE plant_id = ?"
            " AND status IN ('operating','maintenance')"
            " ORDER BY code LIMIT 1",
            "line still operating",
            "pvre_lines_operating",
        ),
        (
            "SELECT code FROM pvre_batches WHERE plant_id = ?"
            " AND status IN ('received','quarantined','accepted')"
            " ORDER BY code LIMIT 1",
            "open intake batch",
            "pvre_batches_open",
        ),
        (
            "SELECT r.code FROM pvre_runs r JOIN pvre_batches b"
            " ON b.id = r.batch_id WHERE b.plant_id = ?"
            " AND r.status = 'recorded' ORDER BY r.code LIMIT 1",
            "unverified recovery run",
            "pvre_runs_unverified",
        ),
        (
            "SELECT code FROM pvre_certs WHERE plant_id = ?"
            " AND status = 'issued' ORDER BY code LIMIT 1",
            "unconfirmed offtake certificate",
            "pvre_certs_unconfirmed",
        ),
    )
    entity.require_no_blockers(store, row, "PV recycling plant", blockers)


def set_plant_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PLANT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = plant_row(store, code)
        entity.check_transition(
            "PV recycling plant", code, str(row["status"]), target, PLANT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row, "created_by", actor, "PV recycling plant", code, "drafted", "approve it"
            )
            _approval_guard(store, row)
            extra = {"approved_by": actor, "approved_on": day}
        if target == "operating":
            sites.check_site_open(row["site_status"], row["site_code"])
            if not int(line_totals(store, row["id"])["operating_lines"]):
                raise errors.ConflictError(
                    f"PV recycling plant {code} has no operating line",
                    code="pvre_no_operating_line",
                )
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "PV recycling plant", code, "drafted", "retire it"
            )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes starts_on {row['starts_on']}",
                    code="pvre_retired_before_start",
                )
            _retire_guard(store, row)
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="pvre_plants",
            label="PV recycling plant",
            row=row,
            target=target,
            transitions=PLANT_TRANSITIONS,
            audit_action="pvreplant.status",
            entity="pvre_plant",
            extra=extra,
        )
        return get_plant(store, code)
