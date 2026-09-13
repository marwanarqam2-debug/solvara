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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, sites, validate
from solvara.entity_decisions import require_reference
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import require_non_negative, require_positive

from solvara.tlag_lagoons_records import (
    LAGOON_STATUSES as LAGOON_STATUSES,
    LAGOON_TRANSITIONS as LAGOON_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    HOURS_PER_YEAR as HOURS_PER_YEAR,
    CYCLES_PER_YEAR as CYCLES_PER_YEAR,
    MIN_RANGE_MILLI_M as MIN_RANGE_MILLI_M,
    MAX_RANGE_MILLI_M as MAX_RANGE_MILLI_M,
    MAX_EXCHANGE_SECONDS as MAX_EXCHANGE_SECONDS,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    lagoon_row as lagoon_row,
    prism_volume_m3 as prism_volume_m3,
    theoretical_wh as theoretical_wh,
    exchange_seconds as exchange_seconds,
    fleet_totals as fleet_totals,
    present_lagoon as present_lagoon,
)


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
            "design annual energy exceeds what the grid export cap" " could carry in a full year",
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
    require_reference(row, "tidal lagoon", "consent_ref", "tlag_consent_ref_missing")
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
            sites.check_site_open(row["site_status"], row["site_code"])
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
