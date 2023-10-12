"""Crop cycles on dual-use plots, split from ``agrivoltaics``.

A cycle is sown against an open-field reference yield; harvest is a
second-person decision recording the actual yield, and the ratio,
variance and total harvest are derived, never stored.
"""

from __future__ import annotations

from solvara import agrivoltaics, entity, errors, validate
from solvara.agrivoltaics import CYCLE_STATUSES, CYCLE_TRANSITIONS
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, ratio_bp, require_positive

_CYCLE_SELECT = (
    "SELECT crop_cycles.*, dual_use_plots.code AS plot_code,"
    " dual_use_plots.plot_kind AS plot_kind,"
    " dual_use_plots.area_milli_ha AS plot_area_milli_ha,"
    " dual_use_plots.min_yield_ratio_bp AS min_yield_ratio_bp,"
    " land_parcels.code AS parcel_code, sites.code AS site_code"
    " FROM crop_cycles"
    " JOIN dual_use_plots ON dual_use_plots.id = crop_cycles.plot_id"
    " JOIN land_parcels ON land_parcels.id = dual_use_plots.parcel_id"
    " JOIN sites ON sites.id = land_parcels.site_id"
)
_CYCLE_SPEC: entity.Spec = (
    "code",
    ("plot", "plot_code"),
    ("parcel", "parcel_code"),
    ("site", "site_code"),
    "crop_name",
    "season_year",
    "sown_on",
    "expected_harvest_on",
    "reference_yield_milli_t_ha",
    entity.milli_field("reference_yield_t_ha", "reference_yield_milli_t_ha"),
    "status",
    "harvested_on",
    "actual_yield_milli_t_ha",
    entity.milli_field("actual_yield_t_ha", "actual_yield_milli_t_ha", optional=True),
    "created_by",
    "harvested_by",
    *entity.SPEC_TAIL,
)
cycle_row = entity.row_lookup(_CYCLE_SELECT, "crop_cycles", "crop cycle")


def yield_ratio_bp(actual_milli: int, reference_milli: int) -> int | None:
    """Actual over reference yield in bp; None on a zero reference."""
    return ratio_bp(actual_milli, reference_milli)


def present_cycle(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CYCLE_SPEC)
    actual = row["actual_yield_milli_t_ha"]
    presented["yield_ratio_bp"] = (
        yield_ratio_bp(int(actual), int(row["reference_yield_milli_t_ha"]))
        if actual is not None
        else None
    )
    presented["yield_variance_bp"] = (
        int(presented["yield_ratio_bp"]) - 10_000  # type: ignore[arg-type]
        if presented["yield_ratio_bp"] is not None
        else None
    )
    presented["meets_min_yield"] = (
        int(presented["yield_ratio_bp"]) >= int(row["min_yield_ratio_bp"])  # type: ignore[arg-type]
        if presented["yield_ratio_bp"] is not None
        else None
    )
    presented["total_yield_milli_t"] = (
        half_up_div(int(actual) * int(row["plot_area_milli_ha"]), 1000)
        if actual is not None
        else None
    )
    presented["season_days"] = (
        parse_day(str(row["expected_harvest_on"])) - parse_day(str(row["sown_on"]))
    ).days
    return presented


get_cycle = entity.derived_presenter(cycle_row, present_cycle)

list_cycles = entity.presenting_lister(
    "list_cycles",
    _CYCLE_SELECT,
    _CYCLE_SPEC,
    "crop_cycles.sown_on, crop_cycles.code",
    (
        ("plot_code", "dual_use_plots.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "crop_cycles.status", validate.choice_filter(CYCLE_STATUSES, "status")),
        ("crop_name", "crop_cycles.crop_name", validate.name_filter("crop_name", max_len=80)),
    ),
    get_cycle,
)


def add_cycle(
    store: Store,
    actor: str,
    *,
    code: str,
    plot_code: str,
    crop_name: str,
    season_year: int,
    sown_on: str,
    expected_harvest_on: str,
    reference_yield_milli_t_ha: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    crop_name = validate.require_name(crop_name, "crop_name", max_len=80)
    if not 1990 <= season_year <= 2100:
        raise errors.ValidationError("season_year must be 1990..2100", code="bad_year")
    sown = parse_day(sown_on, "sown_on")
    expected = parse_day(expected_harvest_on, "expected_harvest_on")
    if expected <= sown:
        raise errors.ValidationError(
            f"expected_harvest_on {expected} must be after sown_on {sown}",
            code="bad_period",
        )
    if sown.year != season_year:
        raise errors.ValidationError(
            f"sown_on {sown} is not in season_year {season_year}", code="season_mismatch"
        )
    require_positive(reference_yield_milli_t_ha, "reference_yield_t_ha")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plot = agrivoltaics.require_active_plot(store, plot_code)
        if plot["plot_kind"] == "livestock":
            raise errors.ConflictError(
                f"dual-use plot {plot_code} is livestock-only; it takes no crop cycles",
                code="plot_not_crop",
            )
        clash = store.fetch_one(
            "SELECT code FROM crop_cycles WHERE plot_id = ?"
            " AND status IN ('planned','sown','growing')"
            " AND sown_on < ? AND ? < expected_harvest_on ORDER BY code LIMIT 1",
            (plot["id"], expected.isoformat(), sown.isoformat()),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"crop cycle overlaps live cycle {clash['code']} on plot {plot_code}",
                code="cycle_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="crop_cycles",
            label="crop cycle",
            values={
                "code": code,
                "plot_id": plot["id"],
                "crop_name": crop_name,
                "season_year": season_year,
                "sown_on": sown.isoformat(),
                "expected_harvest_on": expected.isoformat(),
                "reference_yield_milli_t_ha": reference_yield_milli_t_ha,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="cropcycle.add",
            entity="crop_cycle",
            detail=f"{crop_name} {season_year} on {plot_code} sown {sown}",
            present_row=lambda s, c: get_cycle(s, c),
        )


def set_cycle_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    actual_yield_milli_t_ha: int | None = None,
) -> Payload:
    """planned -> sown -> growing -> harvested (second person, yield)."""
    target = validate.require_choice(status, CYCLE_STATUSES, "status")
    if target == "harvested":
        if actual_yield_milli_t_ha is None:
            raise errors.ValidationError(
                "harvesting needs --actual-yield-t-ha", code="actual_yield_required"
            )
        if actual_yield_milli_t_ha < 0:
            raise errors.ValidationError(
                "actual_yield_t_ha must not be negative", code="negative_value"
            )
    elif actual_yield_milli_t_ha is not None:
        raise errors.ValidationError(
            "actual yield is recorded only at harvest", code="actual_yield_unexpected"
        )
    day = parse_day(on, "harvested_on").isoformat() if on else None
    with store.transaction():
        row = cycle_row(store, code)
        entity.check_transition("crop cycle", code, str(row["status"]), target, CYCLE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "harvested":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"crop cycle {code} was recorded by {actor};"
                " a second person must record the harvest",
            )
            harvested_on = day or parse_day(str(row["expected_harvest_on"])).isoformat()
            if harvested_on < str(row["sown_on"]):
                raise errors.ValidationError(
                    f"harvested_on {harvested_on} precedes sown_on {row['sown_on']}",
                    code="harvest_before_sowing",
                )
            extra = {
                "harvested_by": actor,
                "harvested_on": harvested_on,
                "actual_yield_milli_t_ha": actual_yield_milli_t_ha,
            }
        entity.apply_status_change(
            store,
            actor,
            table="crop_cycles",
            label="crop cycle",
            row=row,
            target=target,
            transitions=CYCLE_TRANSITIONS,
            audit_action="cropcycle.status",
            entity="crop_cycle",
            extra=extra,
        )
        return get_cycle(store, code)
