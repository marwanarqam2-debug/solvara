"""Agrivoltaics: dual-use plots and crop cycles under arrays.

A dual-use plot is the agricultural half of an agrivoltaic parcel:
crops, livestock, or both, sharing the land with a solar array. The
plot carries the promises the rest of the domain is judged against —
the light the crop must still receive, the soil moisture it should
hold, the yield ratio against open-field reference it must reach,
and the landowner's share of revenue. Plots are drafted, activated
only while the parcel's active plots still fit inside the parcel,
suspended, and finally retired; a retired plot takes no new cycles,
schedules, records, rotations or settlements.

Crop cycles are sown against a reference (open-field) yield in exact
milli-tonnes per hectare. Harvest is a second-person decision that
records the actual yield; the yield ratio and total harvest are
always derived in basis points / milli-tonnes, never stored, so the
reported performance can never drift from the recorded yields.
"""

from __future__ import annotations

from solvara import entity, errors, land, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_milliunits, half_up_div, ratio_bp, require_bp, require_positive

PLOT_KINDS = ("crop", "livestock", "mixed")
PLOT_STATUSES = ("draft", "active", "suspended", "retired")
CYCLE_STATUSES = ("planned", "sown", "growing", "harvested", "failed", "cancelled")
LIVE_CYCLE_STATUSES = ("planned", "sown", "growing")

PLOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
CYCLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("sown", "cancelled"),
    "sown": ("growing", "failed", "cancelled"),
    "growing": ("harvested", "failed"),
    "harvested": (),
    "failed": (),
    "cancelled": (),
}

_PLOT_SELECT = (
    "SELECT dual_use_plots.*, land_parcels.code AS parcel_code,"
    " land_parcels.area_milli_ha AS parcel_area_milli_ha,"
    " land_parcels.status AS parcel_status,"
    " sites.code AS site_code, assets.code AS asset_code"
    " FROM dual_use_plots"
    " JOIN land_parcels ON land_parcels.id = dual_use_plots.parcel_id"
    " JOIN sites ON sites.id = land_parcels.site_id"
    " LEFT JOIN assets ON assets.id = dual_use_plots.asset_id"
)
_PLOT_SPEC: entity.Spec = (
    "code",
    ("parcel", "parcel_code"),
    ("site", "site_code"),
    ("asset", "asset_code"),
    "plot_kind",
    "area_milli_ha",
    entity.milli_field("area_ha", "area_milli_ha"),
    "array_coverage_bp",
    entity.bp_field("array_coverage_percent", "array_coverage_bp"),
    "panel_height_milli_m",
    entity.milli_field("panel_height_m", "panel_height_milli_m"),
    "min_light_bp",
    entity.bp_field("min_light_percent", "min_light_bp"),
    "target_moisture_bp",
    "min_yield_ratio_bp",
    "landowner",
    "revenue_share_bp",
    entity.bp_field("revenue_share_percent", "revenue_share_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
plot_row = entity.row_lookup(_PLOT_SELECT, "dual_use_plots", "dual-use plot")


def require_live_plot(store: Store, code: str) -> Row:
    """Plot row for new obligations; retired plots take none."""
    plot = plot_row(store, code)
    if plot["status"] == "retired":
        raise errors.ConflictError(f"dual-use plot {code} is retired", code="plot_retired")
    return plot


def require_active_plot(store: Store, code: str) -> Row:
    """Plot row for field activity; only active plots are worked."""
    plot = require_live_plot(store, code)
    if plot["status"] != "active":
        raise errors.ConflictError(
            f"dual-use plot {code} is {plot['status']}; field activity needs an active plot",
            code="plot_not_active",
        )
    return plot


def present_plot(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PLOT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM crop_cycles WHERE plot_id = ?"
            "   AND status IN ('planned','sown','growing')) AS live_cycles,"
            " (SELECT COUNT(*) FROM crop_cycles WHERE plot_id = ?"
            "   AND status = 'harvested') AS harvested_cycles,"
            " (SELECT COUNT(*) FROM grazing_rotations WHERE plot_id = ?"
            "   AND status = 'active') AS active_rotations,"
            " (SELECT COUNT(*) FROM light_schedules WHERE plot_id = ?"
            "   AND status = 'active') AS active_light_schedules,"
            " (SELECT COALESCE(SUM(landowner_due_cents), 0)"
            "   FROM revenue_shares WHERE plot_id = ?"
            "   AND status IN ('confirmed','settled')) AS due_cents,"
            " (SELECT COALESCE(SUM(landowner_due_cents), 0)"
            "   FROM revenue_shares WHERE plot_id = ?"
            "   AND status = 'settled') AS settled_cents",
            (row["id"],) * 6,
        )
    )
    presented["parcel_area_milli_ha"] = int(row["parcel_area_milli_ha"])
    presented["area_share_bp"] = ratio_bp(
        int(row["area_milli_ha"]), int(row["parcel_area_milli_ha"])
    )
    presented["live_cycles"] = int(totals["live_cycles"])
    presented["harvested_cycles"] = int(totals["harvested_cycles"])
    presented["active_rotations"] = int(totals["active_rotations"])
    presented["active_light_schedules"] = int(totals["active_light_schedules"])
    presented["landowner_due_cents"] = int(totals["due_cents"])
    presented["landowner_settled_cents"] = int(totals["settled_cents"])
    presented["landowner_outstanding_cents"] = int(totals["due_cents"]) - int(
        totals["settled_cents"]
    )
    return presented


get_plot = entity.derived_presenter(plot_row, present_plot)

list_plots = entity.presenting_lister(
    "list_plots",
    _PLOT_SELECT,
    _PLOT_SPEC,
    "dual_use_plots.code",
    (
        ("parcel_code", "land_parcels.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "dual_use_plots.status", validate.choice_filter(PLOT_STATUSES, "status")),
        (
            "plot_kind",
            "dual_use_plots.plot_kind",
            validate.choice_filter(PLOT_KINDS, "plot_kind"),
        ),
    ),
    get_plot,
)


def _resolve_asset(store: Store, asset_code: str | None, parcel: Row) -> int | None:
    if asset_code is None:
        return None
    asset = store.fetch_one(
        "SELECT id, site_id, kind, status FROM assets WHERE code = ?",
        (validate.require_code(asset_code, "asset"),),
    )
    if asset is None:
        raise errors.NotFoundError(f"asset not found: {asset_code}", code="asset_not_found")
    if int(asset["site_id"]) != int(parcel["site_id"]):
        raise errors.ConflictError(
            f"asset {asset_code} is not at the site of parcel {parcel['code']}",
            code="asset_site_mismatch",
        )
    if asset["kind"] != "solar_array":
        raise errors.ConflictError(
            f"asset {asset_code} is a {asset['kind']}; agrivoltaics needs a solar array",
            code="asset_not_array",
        )
    if asset["status"] == "decommissioned":
        raise errors.ConflictError(
            f"asset {asset_code} is decommissioned", code="asset_decommissioned"
        )
    return int(asset["id"])


def add_plot(
    store: Store,
    actor: str,
    *,
    code: str,
    parcel_code: str,
    plot_kind: str,
    area_milli_ha: int,
    array_coverage_bp: int,
    panel_height_milli_m: int,
    min_light_bp: int,
    target_moisture_bp: int,
    min_yield_ratio_bp: int,
    landowner: str,
    revenue_share_bp: int,
    asset_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    plot_kind = validate.require_choice(plot_kind, PLOT_KINDS, "plot_kind")
    require_positive(area_milli_ha, "area_ha")
    require_bp(array_coverage_bp, "array_coverage")
    require_positive(panel_height_milli_m, "panel_height_m")
    require_bp(min_light_bp, "min_light")
    require_bp(target_moisture_bp, "target_moisture")
    if not 0 <= min_yield_ratio_bp <= 20_000:
        raise errors.ValidationError(
            "min_yield_ratio must be between 0% and 200%", code="percent_out_of_range"
        )
    if plot_kind == "livestock" and min_yield_ratio_bp != 0:
        raise errors.ValidationError(
            "a livestock plot has no crop yield promise; min_yield_ratio must be 0",
            code="yield_promise_on_livestock",
        )
    if plot_kind in ("crop", "mixed") and min_light_bp == 0:
        raise errors.ValidationError(
            "a crop plot must promise the crop some light; min_light must be positive",
            code="min_light_required",
        )
    landowner = validate.require_name(landowner, "landowner", max_len=120)
    require_bp(revenue_share_bp, "revenue_share")
    note = validate.optional_text(note, "note")
    with store.transaction():
        parcel = land.require_live_parcel(store, parcel_code)
        if area_milli_ha > int(parcel["area_milli_ha"]):
            raise errors.ValidationError(
                f"plot area {format_milliunits(area_milli_ha)} ha exceeds parcel"
                f" {parcel_code} area {format_milliunits(int(parcel['area_milli_ha']))} ha",
                code="plot_exceeds_parcel",
            )
        asset_id = _resolve_asset(store, asset_code, parcel)
        return entity.create_row(
            store,
            actor,
            table="dual_use_plots",
            label="dual-use plot",
            values={
                "code": code,
                "parcel_id": parcel["id"],
                "asset_id": asset_id,
                "plot_kind": plot_kind,
                "area_milli_ha": area_milli_ha,
                "array_coverage_bp": array_coverage_bp,
                "panel_height_milli_m": panel_height_milli_m,
                "min_light_bp": min_light_bp,
                "target_moisture_bp": target_moisture_bp,
                "min_yield_ratio_bp": min_yield_ratio_bp,
                "landowner": landowner,
                "revenue_share_bp": revenue_share_bp,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="dualplot.add",
            entity="dual_use_plot",
            detail=(
                f"{plot_kind} plot {format_milliunits(area_milli_ha)} ha on {parcel_code}"
                f" for {landowner}"
            ),
            present_row=lambda s, c: get_plot(s, c),
        )


def set_plot_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, PLOT_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active":
            if row["parcel_status"] == "returned":
                raise errors.ConflictError(
                    f"land parcel {row['parcel_code']} has been returned",
                    code="parcel_returned",
                )
            others = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(area_milli_ha), 0) AS area FROM dual_use_plots"
                    " WHERE parcel_id = ? AND status = 'active' AND id != ?",
                    (row["parcel_id"], row["id"]),
                )
            )
            if int(others["area"]) + int(row["area_milli_ha"]) > int(row["parcel_area_milli_ha"]):
                raise errors.ConflictError(
                    f"active plots on parcel {row['parcel_code']} would exceed its area",
                    code="plot_area_exceeded",
                )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM crop_cycles WHERE plot_id = ?"
                    " AND status IN ('planned','sown','growing') ORDER BY code LIMIT 1",
                    "live crop cycle",
                    "plot_cycles_live",
                ),
                (
                    "SELECT code FROM grazing_rotations WHERE plot_id = ?"
                    " AND status IN ('planned','active') ORDER BY code LIMIT 1",
                    "open grazing rotation",
                    "plot_rotations_open",
                ),
                (
                    "SELECT code FROM revenue_shares WHERE plot_id = ?"
                    " AND status IN ('draft','confirmed') ORDER BY code LIMIT 1",
                    "unsettled revenue share",
                    "plot_revenue_unsettled",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"dual-use plot {code} still has {label} {found['code']}",
                        code=error,
                    )

    return entity.lifecycle_status(
        store,
        actor,
        table="dual_use_plots",
        label="dual-use plot",
        lookup=plot_row,
        code=code,
        target=target,
        transitions=PLOT_TRANSITIONS,
        audit_action="dualplot.status",
        entity="dual_use_plot",
        present_row=lambda s, c, _row: get_plot(s, c),
        guard=guard,
    )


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
        plot = require_active_plot(store, plot_code)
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
