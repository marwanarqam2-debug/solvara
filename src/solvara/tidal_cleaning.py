"""Marine-growth cleaning of tidal devices.

Split from tidal_ops at the cleaning seam: plan, second-person
approval and third-hand completion live here, re-exported from
tidal_ops so existing imports are unchanged.
"""

from __future__ import annotations

from solvara import entity, errors, tidal, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_bp, require_non_negative

CLEANING_METHODS = ("rov_brush", "diver_manual", "water_jet")
CLEANING_STATUSES = ("planned", "approved", "completed", "cancelled")
CLEANING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("approved", "cancelled"),
    "approved": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}


_CLEANING_SELECT = (
    "SELECT marine_cleanings.*, tidal_devices.code AS device_code,"
    " tidal_devices.cleaning_trigger_bp AS cleaning_trigger_bp,"
    " sites.code AS site_code FROM marine_cleanings"
    " JOIN tidal_devices ON tidal_devices.id = marine_cleanings.device_id"
    " JOIN sites ON sites.id = tidal_devices.site_id"
)
_CLEANING_SPEC: entity.Spec = (
    "code",
    ("device", "device_code"),
    ("site", "site_code"),
    "method",
    "planned_on",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    "completed_by",
    "completed_on",
    "growth_before_bp",
    entity.bp_field("growth_before_percent", "growth_before_bp", optional=True),
    "growth_after_bp",
    entity.bp_field("growth_after_percent", "growth_after_bp", optional=True),
    "removed_mass_grams",
    entity.kg_field("removed_mass_kg", "removed_mass_grams", optional=True),
    "cost_cents",
    entity.cents_field("cost_usd", "cost_cents", optional=True),
    "downtime_minutes",
    *entity.SPEC_TAIL,
)
cleaning_row = entity.row_lookup(_CLEANING_SELECT, "marine_cleanings", "marine cleaning")


def present_cleaning(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CLEANING_SPEC)
    before, after = row["growth_before_bp"], row["growth_after_bp"]
    presented["cleaning_trigger_bp"] = int(row["cleaning_trigger_bp"])
    if before is not None and after is not None:
        presented["growth_reduction_bp"] = int(before) - int(after)
        presented["growth_reduction_share_bp"] = ratio_bp(int(before) - int(after), int(before))
        presented["was_due"] = int(before) >= int(row["cleaning_trigger_bp"])
        cost = int(row["cost_cents"])
        presented["cost_per_point_cents"] = (
            ratio_bp(cost, int(before) - int(after)) if int(before) > int(after) else None
        )
    else:
        presented["growth_reduction_bp"] = None
        presented["growth_reduction_share_bp"] = None
        presented["was_due"] = None
        presented["cost_per_point_cents"] = None
    return presented


get_cleaning = entity.derived_presenter(cleaning_row, present_cleaning)

list_cleanings = entity.presenting_lister(
    "list_cleanings",
    _CLEANING_SELECT,
    _CLEANING_SPEC,
    "marine_cleanings.planned_on, marine_cleanings.code",
    (
        ("device_code", "tidal_devices.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "marine_cleanings.status", validate.choice_filter(CLEANING_STATUSES, "status")),
        ("method", "marine_cleanings.method", validate.choice_filter(CLEANING_METHODS, "method")),
    ),
    get_cleaning,
)


def add_cleaning(
    store: Store,
    actor: str,
    *,
    code: str,
    device_code: str,
    method: str,
    planned_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, CLEANING_METHODS, "method")
    day = parse_day(planned_on, "planned_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        device = tidal.require_live_device(store, device_code)
        if device["status"] == "planned":
            raise errors.ConflictError(
                f"tidal device {device_code} is still planned; cleaning needs a deployed device",
                code="device_not_deployed",
            )
        return entity.create_row(
            store,
            actor,
            table="marine_cleanings",
            label="marine cleaning",
            values={
                "code": code,
                "device_id": device["id"],
                "method": method,
                "planned_on": day.isoformat(),
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="marineclean.add",
            entity="marine_cleaning",
            detail=f"{method} cleaning of {device_code} planned {day}",
            present_row=lambda s, c: get_cleaning(s, c),
        )


def set_cleaning_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    growth_before_bp: int | None = None,
    growth_after_bp: int | None = None,
    removed_mass_grams: int | None = None,
    cost_cents: int | None = None,
    downtime_minutes: int | None = None,
) -> Payload:
    """planned -> approved (second person) -> completed (third hand)."""
    target = validate.require_choice(status, CLEANING_STATUSES, "status")
    with store.transaction():
        row = cleaning_row(store, code)
        entity.check_transition(
            "marine cleaning", code, str(row["status"]), target, CLEANING_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"marine cleaning {code} was planned by {actor}; a second person must approve it",
            )
            day = parse_day(on, "approved_on") if on else parse_day(str(row["planned_on"]))
            extra = {"approved_by": actor, "approved_on": day.isoformat()}
        elif target == "completed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"marine cleaning {code} was planned by {actor}; another hand must complete it",
            )
            entity.require_second_person(
                row["approved_by"],
                actor,
                f"marine cleaning {code} was approved by {actor}; a third hand must complete it",
            )
            if (
                growth_before_bp is None
                or growth_after_bp is None
                or removed_mass_grams is None
                or cost_cents is None
                or downtime_minutes is None
            ):
                raise errors.ValidationError(
                    "completing a cleaning needs growth before/after, removed mass,"
                    " cost and downtime",
                    code="actuals_required",
                )
            require_bp(growth_before_bp, "growth_before")
            require_bp(growth_after_bp, "growth_after")
            if growth_after_bp > growth_before_bp:
                raise errors.ValidationError(
                    "growth after cleaning cannot exceed growth before",
                    code="growth_increased",
                )
            require_non_negative(removed_mass_grams, "removed_mass")
            require_non_negative(cost_cents, "cost")
            require_non_negative(downtime_minutes, "downtime")
            day = parse_day(on, "completed_on") if on else parse_day(str(row["planned_on"]))
            if day < parse_day(str(row["planned_on"])):
                raise errors.ValidationError(
                    "completed_on precedes the planned date", code="completed_before_planned"
                )
            if row["approved_on"] and day < parse_day(str(row["approved_on"])):
                raise errors.ValidationError(
                    "completed_on precedes approval", code="completed_before_approval"
                )
            extra = {
                "completed_by": actor,
                "completed_on": day.isoformat(),
                "growth_before_bp": growth_before_bp,
                "growth_after_bp": growth_after_bp,
                "removed_mass_grams": removed_mass_grams,
                "cost_cents": cost_cents,
                "downtime_minutes": downtime_minutes,
            }
        entity.apply_status_change(
            store,
            actor,
            table="marine_cleanings",
            label="marine cleaning",
            row=row,
            target=target,
            transitions=CLEANING_TRANSITIONS,
            audit_action="marineclean.status",
            entity="marine_cleaning",
            extra=extra,
        )
        return get_cleaning(store, code)
