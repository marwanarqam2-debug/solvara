"""Tidal lagoons: the impoundment envelope itself.

A lagoon fixes what every turbine, sluice and generation cycle
is judged against: basin area, wall length, mean tidal range,
the operating level band, the grid export cap, the design
annual energy, the consent reference and the target operating
date. The level band must span at least the mean range, and
the design energy may promise no more than the export cap
could carry in a year nor more than the basin physics could
yield over a year of semidiurnal cycles. Approval is
second-person and needs a consent reference, turbine capacity
inside the cap and enough active sluice discharge to exchange
the tidal prism inside half a tidal cycle; operating needs a
commissioned turbine. Prism volume, theoretical cycle energy,
exchange time and capacity factor are derived, never typed.
Distinct from the tidal-stream register, whose devices ride a
current and impound nothing.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

LAGOON_STATUSES = ("draft", "approved", "operating", "decommissioned", "cancelled")
LAGOON_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("operating", "cancelled"),
    "operating": ("decommissioned",),
    "decommissioned": (),
    "cancelled": (),
}
OPEN_STATUSES = ("draft", "approved", "operating")
HOURS_PER_YEAR = 8760
CYCLES_PER_YEAR = 705  # semidiurnal tides
MIN_RANGE_MILLI_M = 1000
MAX_RANGE_MILLI_M = 15_000
# Half a semidiurnal cycle: the prism must exchange inside it.
MAX_EXCHANGE_SECONDS = 22_500

_SELECT = (
    "SELECT tlag_lagoons.*, sites.code AS site_code,"
    " sites.status AS site_status FROM tlag_lagoons"
    " JOIN sites ON sites.id = tlag_lagoons.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "basin_area_milli_km2",
    entity.milli_field("basin_area_km2", "basin_area_milli_km2"),
    "wall_length_milli_m",
    entity.milli_field("wall_length_m", "wall_length_milli_m"),
    "mean_range_milli_m",
    entity.milli_field("mean_range_m", "mean_range_milli_m"),
    "min_level_milli_m",
    entity.milli_field("min_level_m", "min_level_milli_m"),
    "max_level_milli_m",
    entity.milli_field("max_level_m", "max_level_milli_m"),
    "grid_export_cap_w",
    entity.kw_field("grid_export_cap_kw", "grid_export_cap_w"),
    "design_annual_wh",
    entity.kwh_field("design_annual_kwh", "design_annual_wh"),
    "consent_ref",
    "target_operating_on",
    "created_by",
    "approved_by",
    "approved_on",
    "operating_by",
    "operating_on",
    *entity.SPEC_TAIL,
)
lagoon_row = entity.row_lookup(_SELECT, "tlag_lagoons", "tidal lagoon", "tlag_lagoon_not_found")


def prism_volume_m3(basin_area_milli_km2: int, range_milli_m: int) -> int:
    """Water exchanged over one range: area (m2) times range (m)."""
    return basin_area_milli_km2 * range_milli_m


def theoretical_wh(basin_area_milli_km2: int, high_milli_m: int, low_milli_m: int) -> int:
    """Potential energy between two levels above the basin floor.

    E = 1/2 * rho * g * A * (high^2 - low^2) with seawater at
    1025 kg/m3; exact integer arithmetic, half-up to the Wh.
    """
    squares = high_milli_m**2 - low_milli_m**2
    if squares <= 0:
        return 0
    return half_up_div(5_027_625 * basin_area_milli_km2 * squares, 3_600_000_000)


def exchange_seconds(volume_m3: int, discharge_milli_m3s: int) -> int | None:
    """Seconds to exchange the prism at a discharge; None if none."""
    if discharge_milli_m3s <= 0:
        return None
    return half_up_div(volume_m3 * 1000, discharge_milli_m3s)


def fleet_totals(store: Store, lagoon_id: object) -> Row:
    """Turbine, sluice and cycle totals from the live child rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM tlag_turbines WHERE lagoon_id = ?"
            "   AND status <> 'void') AS turbines,"
            " (SELECT COALESCE(SUM(rated_w), 0) FROM tlag_turbines"
            "   WHERE lagoon_id = ? AND status <> 'void')"
            "   AS turbine_capacity_w,"
            " (SELECT COUNT(*) FROM tlag_turbines WHERE lagoon_id = ?"
            "   AND status = 'commissioned') AS commissioned_turbines,"
            " (SELECT COALESCE(SUM(rated_w), 0) FROM tlag_turbines"
            "   WHERE lagoon_id = ? AND status = 'commissioned')"
            "   AS commissioned_capacity_w,"
            " (SELECT COUNT(*) FROM tlag_sluices WHERE lagoon_id = ?"
            "   AND kind = 'sluice' AND status = 'active')"
            "   AS active_sluices,"
            " (SELECT COALESCE(SUM(discharge_milli_m3s), 0)"
            "   FROM tlag_sluices WHERE lagoon_id = ?"
            "   AND kind = 'sluice' AND status = 'active')"
            "   AS active_discharge_milli_m3s,"
            " (SELECT COUNT(*) FROM tlag_sluices WHERE lagoon_id = ?"
            "   AND status = 'maintenance') AS sluices_in_maintenance,"
            " (SELECT COUNT(*) FROM tlag_cycles WHERE lagoon_id = ?"
            "   AND status = 'open') AS open_cycles,"
            " (SELECT COUNT(*) FROM tlag_cycles WHERE lagoon_id = ?"
            "   AND status = 'closed') AS closed_cycles,"
            " (SELECT COALESCE(SUM(actual_wh), 0) FROM tlag_cycles"
            "   WHERE lagoon_id = ? AND status = 'closed')"
            "   AS actual_wh_total",
            (lagoon_id,) * 10,
        )
    )


def present_lagoon(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = fleet_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "turbines",
            "turbine_capacity_w",
            "commissioned_turbines",
            "commissioned_capacity_w",
            "active_sluices",
            "active_discharge_milli_m3s",
            "sluices_in_maintenance",
            "open_cycles",
            "closed_cycles",
            "actual_wh_total",
        )
    )
    area = int(row["basin_area_milli_km2"])
    span = int(row["max_level_milli_m"]) - int(row["min_level_milli_m"])
    prism = prism_volume_m3(area, int(row["mean_range_milli_m"]))
    cycle_wh = theoretical_wh(area, int(row["mean_range_milli_m"]), 0)
    presented["level_span_milli_m"] = span
    presented["prism_volume_m3"] = prism
    presented["theoretical_cycle_wh"] = cycle_wh
    presented["theoretical_annual_wh"] = cycle_wh * CYCLES_PER_YEAR
    presented["design_share_of_theoretical_bp"] = ratio_bp(
        int(row["design_annual_wh"]), cycle_wh * CYCLES_PER_YEAR
    )
    presented["grid_headroom_w"] = int(row["grid_export_cap_w"]) - int(
        totals["turbine_capacity_w"]
    )
    presented["grid_claimed_bp"] = ratio_bp(
        int(totals["turbine_capacity_w"]), int(row["grid_export_cap_w"])
    )
    presented["exchange_seconds"] = exchange_seconds(
        prism, int(totals["active_discharge_milli_m3s"])
    )
    presented["design_cf_bp"] = ratio_bp(
        int(row["design_annual_wh"]),
        int(totals["turbine_capacity_w"]) * HOURS_PER_YEAR,
    )
    return presented


get_lagoon = entity.derived_presenter(lagoon_row, present_lagoon)
list_lagoons = entity.presenting_lister(
    "list_lagoons",
    _SELECT,
    _SPEC,
    "tlag_lagoons.target_operating_on, tlag_lagoons.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "tlag_lagoons.status", validate.choice_filter(LAGOON_STATUSES, "status")),
    ),
    get_lagoon,
)


def require_open_lagoon(store: Store, code: str) -> Row:
    """Lagoon row for a child record; closed lagoons take none."""
    row = lagoon_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"tidal lagoon {code} is {row['status']}", code="tlag_lagoon_closed"
        )
    return row


def add_lagoon(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    basin_area_milli_km2: int,
    wall_length_milli_m: int,
    mean_range_milli_m: int,
    min_level_milli_m: int,
    max_level_milli_m: int,
    grid_export_cap_w: int,
    design_annual_wh: int,
    target_operating_on: str,
    consent_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_positive(basin_area_milli_km2, "basin_area")
    require_positive(wall_length_milli_m, "wall_length")
    require_positive(mean_range_milli_m, "mean_range")
    require_non_negative(min_level_milli_m, "min_level")
    require_positive(max_level_milli_m, "max_level")
    require_positive(grid_export_cap_w, "grid_export_cap")
    require_positive(design_annual_wh, "design_annual")
    if not MIN_RANGE_MILLI_M <= mean_range_milli_m <= MAX_RANGE_MILLI_M:
        raise errors.ValidationError(
            "mean tidal range outside the 1..15 m band lagoons are built for",
            code="tlag_range_out_of_band",
        )
    if max_level_milli_m - min_level_milli_m < mean_range_milli_m:
        raise errors.ValidationError(
            "operating level band must span at least the mean tidal range",
            code="tlag_level_band_below_range",
        )
    if design_annual_wh > grid_export_cap_w * HOURS_PER_YEAR:
        raise errors.ValidationError(
            "design annual energy exceeds what the grid export cap"
            " could carry in a full year",
            code="tlag_design_above_grid_cap",
        )
    annual_cap = theoretical_wh(basin_area_milli_km2, mean_range_milli_m, 0) * CYCLES_PER_YEAR
    if design_annual_wh > annual_cap:
        raise errors.ValidationError(
            "design annual energy exceeds the basin physics over"
            f" {CYCLES_PER_YEAR} semidiurnal cycles ({annual_cap} Wh)",
            code="tlag_design_above_physics",
        )
    target = parse_day(target_operating_on, "target_operating_on").isoformat()
    consent_ref = validate.optional_text(consent_ref, "consent_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="tlag_lagoons",
            label="tidal lagoon",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "status": "draft",
                "basin_area_milli_km2": basin_area_milli_km2,
                "wall_length_milli_m": wall_length_milli_m,
                "mean_range_milli_m": mean_range_milli_m,
                "min_level_milli_m": min_level_milli_m,
                "max_level_milli_m": max_level_milli_m,
                "grid_export_cap_w": grid_export_cap_w,
                "design_annual_wh": design_annual_wh,
                "consent_ref": consent_ref,
                "target_operating_on": target,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "operating_by": None,
                "operating_on": None,
                "note": note,
            },
            audit_action="tlaglagoon.add",
            entity="tlag_lagoon",
            detail=f"{site_code} basin {basin_area_milli_km2} milli-km2"
            f" range {mean_range_milli_m} milli-m",
            present_row=lambda s, c: get_lagoon(s, c),
        )


def _exchange_guard(store: Store, row: Row) -> None:
    totals = fleet_totals(store, row["id"])
    prism = prism_volume_m3(int(row["basin_area_milli_km2"]), int(row["mean_range_milli_m"]))
    seconds = exchange_seconds(prism, int(totals["active_discharge_milli_m3s"]))
    if seconds is None or seconds > MAX_EXCHANGE_SECONDS:
        raise errors.ConflictError(
            f"tidal lagoon {row['code']} cannot exchange its prism"
            " inside half a tidal cycle at the active sluice discharge",
            code="tlag_prism_exchange_too_slow",
        )


def _approval_guard(store: Store, row: Row) -> None:
    if not str(row["consent_ref"]).strip():
        raise errors.ConflictError(
            f"tidal lagoon {row['code']} has no consent_ref",
            code="tlag_consent_ref_missing",
        )
    totals = fleet_totals(store, row["id"])
    if not int(totals["turbines"]):
        raise errors.ConflictError(
            f"tidal lagoon {row['code']} has no turbines before approval",
            code="tlag_no_turbines",
        )
    _exchange_guard(store, row)


def set_lagoon_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LAGOON_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = lagoon_row(store, code)
        entity.check_transition(
            "tidal lagoon", code, str(row["status"]), target, LAGOON_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("approved", "operating"):
            entity.second_person(
                row, "created_by", actor, "tidal lagoon", code, "drafted", f"mark it {target}"
            )
        if target == "approved":
            _approval_guard(store, row)
            extra = {"approved_by": actor, "approved_on": day}
        if target == "operating":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            totals = fleet_totals(store, row["id"])
            if not int(totals["commissioned_turbines"]):
                raise errors.ConflictError(
                    f"tidal lagoon {code} has no commissioned turbine",
                    code="tlag_no_commissioned_turbine",
                )
            _exchange_guard(store, row)
            extra = {"operating_by": actor, "operating_on": day}
        if target in ("decommissioned", "cancelled"):
            totals = fleet_totals(store, row["id"])
            if int(totals["open_cycles"]):
                raise errors.ConflictError(
                    f"tidal lagoon {code} still has an open generation cycle",
                    code="tlag_cycles_open",
                )
        entity.apply_status_change(
            store,
            actor,
            table="tlag_lagoons",
            label="tidal lagoon",
            row=row,
            target=target,
            transitions=LAGOON_TRANSITIONS,
            audit_action="tlaglagoon.status",
            entity="tlag_lagoon",
            extra=extra,
        )
        return get_lagoon(store, code)
