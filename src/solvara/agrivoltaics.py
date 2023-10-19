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
from solvara.units import format_milliunits, ratio_bp, require_bp, require_positive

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
plot_row = entity.row_lookup(_PLOT_SELECT, "dual_use_plots", "dual use plot")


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
            label="dual use plot",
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
        label="dual use plot",
        lookup=plot_row,
        code=code,
        target=target,
        transitions=PLOT_TRANSITIONS,
        audit_action="dualplot.status",
        entity="dual_use_plot",
        present_row=lambda s, c, _row: get_plot(s, c),
        guard=guard,
    )
