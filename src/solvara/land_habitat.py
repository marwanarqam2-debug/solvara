"""Habitat units: the biodiversity ledger on a land parcel.

Split from ``land`` (parcels) at the habitat seam: a baseline unit
score, a target that may never sit below that baseline, and the
current score as management progresses. Net gain and progress are
always derived in basis points, never stored, and a habitat is only
``achieved`` once its current score reaches its target. Re-exported
from ``land``.
"""

from __future__ import annotations

from solvara import entity, errors, land, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_milliunits, half_up_div

HABITAT_TYPES = ("grassland", "woodland", "wetland", "hedgerow", "other")
HABITAT_CONDITIONS = ("poor", "moderate", "good")
HABITAT_STATUSES = ("baseline", "managed", "achieved", "failed")


HABITAT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "baseline": ("managed", "failed"),
    "managed": ("achieved", "failed"),
    "achieved": ("managed", "failed"),
    "failed": ("managed",),
}


_HABITAT_SELECT = (
    "SELECT habitat_units.*, land_parcels.code AS parcel_code,"
    " land_parcels.current_use AS parcel_use,"
    " land_parcels.area_milli_ha AS parcel_area_milli_ha,"
    " sites.code AS site_code FROM habitat_units"
    " JOIN land_parcels ON land_parcels.id = habitat_units.parcel_id"
    " JOIN sites ON sites.id = land_parcels.site_id"
)
_HABITAT_SPEC: entity.Spec = (
    "code",
    ("parcel", "parcel_code"),
    ("site", "site_code"),
    "habitat_type",
    "baseline_units_milli",
    entity.milli_field("baseline_units", "baseline_units_milli"),
    "current_units_milli",
    entity.milli_field("current_units", "current_units_milli"),
    "target_units_milli",
    entity.milli_field("target_units", "target_units_milli"),
    "condition",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
habitat_row = entity.row_lookup(_HABITAT_SELECT, "habitat_units", "habitat unit")


def progress_bp(current_milli: int, baseline_milli: int, target_milli: int) -> int:
    """Share of the baseline-to-target climb already made, in bp.

    A flat target (target == baseline) is fully progressed once the
    current score holds the baseline, and reports the shortfall as a
    negative share of the baseline otherwise.
    """
    climb = target_milli - baseline_milli
    if climb > 0:
        return half_up_div((current_milli - baseline_milli) * 10_000, climb)
    if current_milli >= target_milli:
        return 10_000
    return land.net_gain_bp(current_milli, baseline_milli) or 0


def present_habitat(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _HABITAT_SPEC)
    baseline = int(row["baseline_units_milli"])
    current = int(row["current_units_milli"])
    target = int(row["target_units_milli"])
    presented["net_gain_bp"] = land.net_gain_bp(current, baseline)
    presented["target_gain_bp"] = land.net_gain_bp(target, baseline)
    presented["progress_bp"] = progress_bp(current, baseline, target)
    presented["shortfall_units_milli"] = max(target - current, 0)
    presented["units_per_ha_milli"] = half_up_div(
        current * 1_000_000, int(row["parcel_area_milli_ha"])
    )
    return presented


get_habitat = entity.derived_presenter(habitat_row, present_habitat)


list_habitats = entity.presenting_lister(
    "list_habitats",
    _HABITAT_SELECT,
    _HABITAT_SPEC,
    "habitat_units.code",
    (
        ("parcel_code", "land_parcels.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "habitat_units.status", validate.choice_filter(HABITAT_STATUSES, "status")),
        (
            "habitat_type",
            "habitat_units.habitat_type",
            validate.choice_filter(HABITAT_TYPES, "habitat_type"),
        ),
    ),
    get_habitat,
)


def add_habitat(
    store: Store,
    actor: str,
    *,
    code: str,
    parcel_code: str,
    habitat_type: str,
    baseline_units_milli: int,
    target_units_milli: int,
    current_units_milli: int | None = None,
    condition: str = "moderate",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    habitat_type = validate.require_choice(habitat_type, HABITAT_TYPES, "habitat_type")
    condition = validate.require_choice(condition, HABITAT_CONDITIONS, "condition")
    if baseline_units_milli < 0 or target_units_milli < 0:
        raise errors.ValidationError("habitat units must not be negative", code="negative_value")
    if target_units_milli < baseline_units_milli:
        raise errors.ValidationError(
            f"target units {format_milliunits(target_units_milli)} sit below"
            f" baseline {format_milliunits(baseline_units_milli)};"
            " net gain cannot be planned backwards",
            code="target_below_baseline",
        )
    current = baseline_units_milli if current_units_milli is None else current_units_milli
    if current < 0:
        raise errors.ValidationError("current units must not be negative", code="negative_value")
    note = validate.optional_text(note, "note")
    with store.transaction():
        parcel = land.require_live_parcel(store, parcel_code)
        return entity.create_row(
            store,
            actor,
            table="habitat_units",
            label="habitat unit",
            values={
                "code": code,
                "parcel_id": parcel["id"],
                "habitat_type": habitat_type,
                "baseline_units_milli": baseline_units_milli,
                "current_units_milli": current,
                "target_units_milli": target_units_milli,
                "condition": condition,
                "status": "baseline",
                "created_by": actor,
                "note": note,
            },
            audit_action="habitat.add",
            entity="habitat_unit",
            detail=(
                f"{habitat_type} baseline"
                f" {format_milliunits(baseline_units_milli)} target"
                f" {format_milliunits(target_units_milli)} on {parcel_code}"
            ),
            present_row=lambda s, c: get_habitat(s, c),
        )


def set_habitat_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    current_units_milli: int | None = None,
    condition: str | None = None,
) -> Payload:
    """Move a habitat through its lifecycle, optionally rescoring it.

    Rescoring rides along with the status move so a survey-driven
    current score and the status it justifies land together; an
    ``achieved`` move is refused while the (possibly just updated)
    current score still sits below target.
    """
    target = validate.require_choice(status, HABITAT_STATUSES, "status")
    new_condition = (
        validate.require_choice(condition, HABITAT_CONDITIONS, "condition")
        if condition is not None
        else None
    )
    if current_units_milli is not None and current_units_milli < 0:
        raise errors.ValidationError("current units must not be negative", code="negative_value")
    with store.transaction():
        row = habitat_row(store, code)
        entity.check_transition(
            "habitat unit", code, str(row["status"]), target, HABITAT_TRANSITIONS
        )
        current = (
            int(row["current_units_milli"]) if current_units_milli is None else current_units_milli
        )
        if target == "achieved" and current < int(row["target_units_milli"]):
            raise errors.ConflictError(
                f"habitat unit {code} holds"
                f" {format_milliunits(current)} units against a target of"
                f" {format_milliunits(int(row['target_units_milli']))};"
                " it cannot be achieved yet",
                code="habitat_below_target",
            )
        extra: dict[str, object] = {}
        if current_units_milli is not None:
            extra["current_units_milli"] = current_units_milli
        if new_condition is not None:
            extra["condition"] = new_condition
        entity.apply_status_change(
            store,
            actor,
            table="habitat_units",
            label="habitat unit",
            row=row,
            target=target,
            transitions=HABITAT_TRANSITIONS,
            audit_action="habitat.status",
            entity="habitat_unit",
            extra=extra,
            audit_detail=(
                f"{row['status']}->{target} current" f" {format_milliunits(current)} units"
            ),
        )
        return get_habitat(store, code)
