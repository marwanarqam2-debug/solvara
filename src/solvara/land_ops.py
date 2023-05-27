"""Land works and grazing agreements: activity on parcels.

Land works are the physical interventions that move habitat scores —
seeding, planting, fencing, drainage, grazing rotation — each with a
contractor and an exact cent cost. A work is planned, started, then
completed by a second person (the planner cannot sign off their own
work) with the completion date recorded; cancellation is open until
completion. Completed cost is what the works ledger totals.

Grazing agreements let a grazier run livestock on a grazing or
habitat parcel for a fixed term at an exact rent. Only one agreement
may be active on a parcel at a time: activation refuses any overlap
with a live agreement, while drafts may be prepared ahead. An
agreement expires only once its term has actually ended, and may be
terminated early from draft or active.
"""

from __future__ import annotations

from solvara import entity, land
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import format_cents, half_up_div, require_non_negative, require_positive
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
    require_name,
)

WORK_TYPES = ("seeding", "planting", "fencing", "drainage", "grazing_rotation", "other")
WORK_STATUSES = ("planned", "in_progress", "completed", "cancelled")
LIVESTOCK_TYPES = ("sheep", "cattle", "goats", "horses", "pigs", "other")
GRAZING_STATUSES = ("draft", "active", "expired", "terminated")
GRAZABLE_USES = ("grazing", "habitat")

WORK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
GRAZING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("expired", "terminated"),
    "expired": (),
    "terminated": (),
}

_WORK_SELECT = (
    "SELECT land_works.*, land_parcels.code AS parcel_code,"
    " sites.code AS site_code FROM land_works"
    " JOIN land_parcels ON land_parcels.id = land_works.parcel_id"
    " JOIN sites ON sites.id = land_parcels.site_id"
)
_WORK_SPEC: entity.Spec = (
    "code",
    ("parcel", "parcel_code"),
    ("site", "site_code"),
    "work_type",
    "planned_on",
    "completed_on",
    "contractor",
    "cost_cents",
    entity.cents_field("cost", "cost_cents"),
    "status",
    "created_by",
    "completed_by",
    *entity.SPEC_TAIL,
)
work_row = entity.row_lookup(_WORK_SELECT, "land_works", "land work")


def present_work(row: Row) -> Payload:
    presented = entity.present(row, _WORK_SPEC)
    completed = row["completed_on"]
    presented["days_late"] = (
        (parse_day(str(completed)) - parse_day(str(row["planned_on"]))).days if completed else None
    )
    presented["open"] = row["status"] in ("planned", "in_progress")
    return presented


def get_work(store: Store, code: str) -> Payload:
    return present_work(work_row(store, code))


def list_works(
    store: Store,
    *,
    parcel_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    work_type: str | None = None,
) -> list[Payload]:
    rows = entity.list_filtered(
        store,
        _WORK_SELECT,
        _WORK_SPEC,
        "land_works.planned_on, land_works.code",
        (
            ("land_parcels.code", optional_code(parcel_code)),
            ("sites.code", optional_code(site_code)),
            ("land_works.status", choice_filter(WORK_STATUSES, "status")(status)),
            (
                "land_works.work_type",
                choice_filter(WORK_TYPES, "work_type")(work_type),
            ),
        ),
    )
    return [get_work(store, str(row["code"])) for row in rows]


def add_work(
    store: Store,
    actor: str,
    *,
    code: str,
    parcel_code: str,
    work_type: str,
    planned_on: str,
    contractor: str,
    cost_cents: int,
    note: str = "",
) -> Payload:
    code = require_code(code)
    work_type = require_choice(work_type, WORK_TYPES, "work_type")
    contractor = require_name(contractor, "contractor", max_len=120)
    require_non_negative(cost_cents, "cost")
    planned = parse_day(planned_on, "planned_on")
    note = optional_text(note, "note")
    with store.transaction():
        parcel = land.require_live_parcel(store, parcel_code)
        if planned.isoformat() < str(parcel["acquired_on"]):
            raise ValidationError(
                f"planned_on {planned} precedes acquisition"
                f" {parcel['acquired_on']} of parcel {parcel_code}",
                code="work_before_acquisition",
            )
        return entity.create_row(
            store,
            actor,
            table="land_works",
            label="land work",
            values={
                "code": code,
                "parcel_id": parcel["id"],
                "work_type": work_type,
                "planned_on": planned.isoformat(),
                "contractor": contractor,
                "cost_cents": cost_cents,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="landwork.add",
            entity="land_work",
            detail=f"{work_type} by {contractor} costing {format_cents(cost_cents)}",
            present_row=lambda s, c: get_work(s, c),
        )


def set_work_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """planned -> in_progress -> completed (second person), or cancelled."""
    target = require_choice(status, WORK_STATUSES, "status")
    day = parse_day(on, "completed_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = work_row(store, code)
        entity.check_transition("land work", code, str(row["status"]), target, WORK_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "completed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"land work {code} was planned by {actor};" " a second person must complete it",
            )
            if day < str(row["planned_on"]):
                raise ValidationError(
                    f"completed_on {day} precedes planned date {row['planned_on']}",
                    code="completed_before_planned",
                )
            extra = {"completed_by": actor, "completed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="land_works",
            label="land work",
            row=row,
            target=target,
            transitions=WORK_TRANSITIONS,
            audit_action="landwork.status",
            entity="land_work",
            extra=extra,
        )
        return get_work(store, code)


_GRAZING_SELECT = (
    "SELECT grazing_agreements.*, land_parcels.code AS parcel_code,"
    " land_parcels.area_milli_ha AS parcel_area_milli_ha,"
    " sites.code AS site_code FROM grazing_agreements"
    " JOIN land_parcels ON land_parcels.id = grazing_agreements.parcel_id"
    " JOIN sites ON sites.id = land_parcels.site_id"
)
_GRAZING_SPEC: entity.Spec = (
    "code",
    ("parcel", "parcel_code"),
    ("site", "site_code"),
    "grazier",
    "livestock_type",
    "head_count",
    "starts_on",
    "ends_on",
    "rent_cents",
    entity.cents_field("rent", "rent_cents"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
grazing_row = entity.row_lookup(_GRAZING_SELECT, "grazing_agreements", "grazing agreement")


def present_grazing(row: Row) -> Payload:
    presented = entity.present(row, _GRAZING_SPEC)
    presented["term_days"] = (
        parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))
    ).days
    presented["rent_per_head_cents"] = half_up_div(int(row["rent_cents"]), int(row["head_count"]))
    presented["head_per_ha_milli"] = half_up_div(
        int(row["head_count"]) * 1_000_000, int(row["parcel_area_milli_ha"])
    )
    return presented


def get_grazing(store: Store, code: str) -> Payload:
    return present_grazing(grazing_row(store, code))


def list_grazing(
    store: Store,
    *,
    parcel_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    livestock_type: str | None = None,
) -> list[Payload]:
    rows = entity.list_filtered(
        store,
        _GRAZING_SELECT,
        _GRAZING_SPEC,
        "grazing_agreements.starts_on, grazing_agreements.code",
        (
            ("land_parcels.code", optional_code(parcel_code)),
            ("sites.code", optional_code(site_code)),
            (
                "grazing_agreements.status",
                choice_filter(GRAZING_STATUSES, "status")(status),
            ),
            (
                "grazing_agreements.livestock_type",
                choice_filter(LIVESTOCK_TYPES, "livestock_type")(livestock_type),
            ),
        ),
    )
    return [get_grazing(store, str(row["code"])) for row in rows]


def add_grazing(
    store: Store,
    actor: str,
    *,
    code: str,
    parcel_code: str,
    grazier: str,
    livestock_type: str,
    head_count: int,
    starts_on: str,
    ends_on: str,
    rent_cents: int,
    note: str = "",
) -> Payload:
    code = require_code(code)
    grazier = require_name(grazier, "grazier", max_len=120)
    livestock_type = require_choice(livestock_type, LIVESTOCK_TYPES, "livestock_type")
    require_positive(head_count, "head_count")
    require_non_negative(rent_cents, "rent")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise ValidationError(f"ends_on {ends} must be after starts_on {starts}", code="bad_period")
    note = optional_text(note, "note")
    with store.transaction():
        parcel = land.require_live_parcel(store, parcel_code)
        if parcel["current_use"] not in GRAZABLE_USES:
            raise ConflictError(
                f"land parcel {parcel_code} is in {parcel['current_use']} use;"
                " grazing needs a grazing or habitat parcel",
                code="parcel_not_grazable",
            )
        if starts.isoformat() < str(parcel["acquired_on"]):
            raise ValidationError(
                f"starts_on {starts} precedes acquisition"
                f" {parcel['acquired_on']} of parcel {parcel_code}",
                code="grazing_before_acquisition",
            )
        return entity.create_row(
            store,
            actor,
            table="grazing_agreements",
            label="grazing agreement",
            values={
                "code": code,
                "parcel_id": parcel["id"],
                "grazier": grazier,
                "livestock_type": livestock_type,
                "head_count": head_count,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "rent_cents": rent_cents,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="grazing.add",
            entity="grazing_agreement",
            detail=(
                f"{head_count} {livestock_type} for {grazier}" f" {starts}..{ends} on {parcel_code}"
            ),
            present_row=lambda s, c: get_grazing(s, c),
        )


def set_grazing_status(store: Store, actor: str, code: str, status: str) -> Payload:
    """draft -> active (no parcel overlap) -> expired, or terminated."""
    target = require_choice(status, GRAZING_STATUSES, "status")

    def guard(row: Row) -> None:
        if target != "active":
            return
        clash = entity.overlapping_code(
            store,
            "grazing_agreements",
            equals={"parcel_id": row["parcel_id"]},
            statuses=("active",),
            row=row,
        )
        if clash is not None:
            raise ConflictError(
                f"grazing agreement {code} overlaps active agreement"
                f" {clash} on parcel {row['parcel_code']}",
                code="grazing_overlap",
            )

    return entity.lifecycle_status(
        store,
        actor,
        table="grazing_agreements",
        label="grazing agreement",
        lookup=grazing_row,
        code=code,
        target=target,
        transitions=GRAZING_TRANSITIONS,
        audit_action="grazing.status",
        entity="grazing_agreement",
        present_row=lambda s, c, _row: get_grazing(s, c),
        guard=guard,
        expires_on="ends_on",
    )
