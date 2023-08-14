"""Black-start units and their cranking paths.

A black-start unit is an asset that can start without grid supply —
a battery, a grid-forming inverter, a diesel genset, a hydro or gas
turbine — and crank other plant back to life. It declares the
cranking power and energy it can deliver, how long it takes to
start, what it burns (or the charge it holds) and the minimum
reserve, in basis points, below which it is not ready. One asset
carries at most one unit register entry, the cranking power may
never exceed the asset rating, and a battery unit's cranking energy
may never exceed the battery capacity: the register cannot promise
more than the iron can deliver.

A cranking path is the switching route that carries that power to
station service, a feeder or a transformer. Paths are drafted, then
approved by a second person; approval is refused while the path,
after its stated losses, cannot carry the unit's full cranking
power. A unit may only become ``available`` once an approved path
exists, and retiring a unit is refused while restoration steps,
open drills or readiness work still reference it as live plant.
"""

from __future__ import annotations

from solvara import assets, entity, sites, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    format_kw,
    format_kwh,
    half_up_div,
    ratio_bp,
    require_bp,
    require_positive,
)

SOURCE_KINDS = (
    "battery",
    "grid_forming_inverter",
    "diesel_genset",
    "gas_turbine",
    "hydro_turbine",
    "other",
)
FUEL_KINDS = ("none", "diesel", "gas", "hydrogen", "battery_charge")
UNIT_STATUSES = ("registered", "available", "unavailable", "maintenance", "retired")

# Which asset kinds can host each source kind. A battery unit sits on
# a battery, a grid-forming unit on an inverter or battery; rotating
# plant is registered against the inverter that synchronises it.
SOURCE_ASSET_KINDS: dict[str, tuple[str, ...]] = {
    "battery": ("battery",),
    "grid_forming_inverter": ("inverter", "battery"),
    "diesel_genset": ("inverter",),
    "gas_turbine": ("inverter",),
    "hydro_turbine": ("inverter",),
    "other": assets.ASSET_KINDS,
}
SOURCE_FUEL_KINDS: dict[str, tuple[str, ...]] = {
    "battery": ("battery_charge",),
    "grid_forming_inverter": ("battery_charge", "none"),
    "diesel_genset": ("diesel",),
    "gas_turbine": ("gas", "hydrogen"),
    "hydro_turbine": ("none",),
    "other": FUEL_KINDS,
}

UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "registered": ("available", "unavailable", "maintenance", "retired"),
    "available": ("unavailable", "maintenance", "retired"),
    "unavailable": ("available", "maintenance", "retired"),
    "maintenance": ("available", "unavailable", "retired"),
    "retired": (),
}

_UNIT_SELECT = (
    "SELECT blackstart_units.*, sites.code AS site_code,"
    " assets.code AS asset_code, assets.kind AS asset_kind,"
    " assets.rated_power_w AS asset_rated_power_w,"
    " assets.capacity_wh AS asset_capacity_wh,"
    " assets.status AS asset_status FROM blackstart_units"
    " JOIN sites ON sites.id = blackstart_units.site_id"
    " JOIN assets ON assets.id = blackstart_units.asset_id"
)
_UNIT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("asset", "asset_code"),
    "asset_kind",
    "source_kind",
    "cranking_power_w",
    entity.kw_field("cranking_kw", "cranking_power_w"),
    "cranking_energy_wh",
    entity.kwh_field("cranking_kwh", "cranking_energy_wh"),
    "start_time_seconds",
    "fuel_kind",
    "min_reserve_bp",
    entity.bp_field("min_reserve_percent", "min_reserve_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_UNIT_SELECT, "blackstart_units", "black-start unit")


def cranking_minutes(energy_wh: int, power_w: int) -> int:
    """Whole minutes the cranking energy sustains full power."""
    return half_up_div(energy_wh * 60, power_w)


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _UNIT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM cranking_paths WHERE unit_id = ?)"
            "   AS path_count,"
            " (SELECT COUNT(*) FROM cranking_paths WHERE unit_id = ?"
            "   AND status = 'approved') AS approved_path_count,"
            " (SELECT COUNT(*) FROM readiness_checks WHERE unit_id = ?"
            "   AND status = 'verified') AS verified_check_count,"
            " (SELECT MAX(checked_on) FROM readiness_checks"
            "   WHERE unit_id = ? AND status = 'verified')"
            "   AS latest_verified_check_on,"
            " (SELECT COUNT(*) FROM restoration_steps WHERE unit_id = ?"
            "   AND status IN ('pending','in_progress')) AS open_steps",
            (row["id"],) * 5,
        )
    )
    presented["asset_rated_power_w"] = int(row["asset_rated_power_w"])
    presented["asset_capacity_wh"] = int(row["asset_capacity_wh"])
    presented["asset_status"] = row["asset_status"]
    presented["cranking_share_of_rating_bp"] = ratio_bp(
        int(row["cranking_power_w"]), int(row["asset_rated_power_w"])
    )
    presented["sustained_cranking_minutes"] = cranking_minutes(
        int(row["cranking_energy_wh"]), int(row["cranking_power_w"])
    )
    presented["path_count"] = int(totals["path_count"])
    presented["approved_path_count"] = int(totals["approved_path_count"])
    presented["verified_check_count"] = int(totals["verified_check_count"])
    presented["latest_verified_check_on"] = totals["latest_verified_check_on"]
    presented["open_step_count"] = int(totals["open_steps"])
    presented["has_approved_path"] = int(totals["approved_path_count"]) > 0
    return presented


get_unit = entity.derived_presenter(unit_row, present_unit)

list_units = entity.presenting_lister(
    "list_units",
    _UNIT_SELECT,
    _UNIT_SPEC,
    "blackstart_units.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("asset_code", "assets.code", validate.optional_code),
        ("status", "blackstart_units.status", validate.choice_filter(UNIT_STATUSES, "status")),
        (
            "source_kind",
            "blackstart_units.source_kind",
            validate.choice_filter(SOURCE_KINDS, "source_kind"),
        ),
        (
            "fuel_kind",
            "blackstart_units.fuel_kind",
            validate.choice_filter(FUEL_KINDS, "fuel_kind"),
        ),
    ),
    get_unit,
)


def add_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    asset_code: str,
    source_kind: str,
    cranking_power_w: int,
    cranking_energy_wh: int,
    start_time_seconds: int,
    fuel_kind: str,
    min_reserve_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    source_kind = validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")
    fuel_kind = validate.require_choice(fuel_kind, FUEL_KINDS, "fuel_kind")
    if fuel_kind not in SOURCE_FUEL_KINDS[source_kind]:
        raise ValidationError(
            f"a {source_kind} unit does not run on {fuel_kind};"
            f" expected one of {', '.join(SOURCE_FUEL_KINDS[source_kind])}",
            code="fuel_kind_mismatch",
        )
    require_positive(cranking_power_w, "cranking_power")
    require_positive(cranking_energy_wh, "cranking_energy")
    if not 1 <= start_time_seconds <= 3600:
        raise ValidationError("start_time_seconds must be 1..3600", code="start_time_out_of_range")
    require_bp(min_reserve_bp, "min_reserve")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        asset = assets.get_asset_row(store, asset_code)
        if int(asset["site_id"]) != int(site["id"]):
            raise ValidationError(
                f"asset {asset_code} is not at site {site_code}",
                code="asset_site_mismatch",
            )
        if asset["kind"] not in SOURCE_ASSET_KINDS[source_kind]:
            raise ConflictError(
                f"a {source_kind} unit cannot sit on a {asset['kind']} asset",
                code="source_asset_mismatch",
            )
        if asset["status"] == "decommissioned":
            raise ConflictError(
                f"asset {asset_code} is decommissioned", code="asset_decommissioned"
            )
        if cranking_power_w > int(asset["rated_power_w"]):
            raise ValidationError(
                f"cranking power {format_kw(cranking_power_w)} kW exceeds"
                f" the {format_kw(int(asset['rated_power_w']))} kW rating"
                f" of asset {asset_code}",
                code="cranking_above_rating",
            )
        capacity = int(asset["capacity_wh"])
        if capacity > 0 and cranking_energy_wh > capacity:
            raise ValidationError(
                f"cranking energy {format_kwh(cranking_energy_wh)} kWh exceeds"
                f" the {format_kwh(capacity)} kWh capacity of asset {asset_code}",
                code="cranking_above_capacity",
            )
        taken = store.fetch_one(
            "SELECT code FROM blackstart_units WHERE asset_id = ?", (asset["id"],)
        )
        if taken is not None:
            raise ConflictError(
                f"asset {asset_code} already carries black-start unit {taken['code']}",
                code="asset_already_registered",
            )
        return entity.create_row(
            store,
            actor,
            table="blackstart_units",
            label="black-start unit",
            values={
                "code": code,
                "site_id": site["id"],
                "asset_id": asset["id"],
                "source_kind": source_kind,
                "cranking_power_w": cranking_power_w,
                "cranking_energy_wh": cranking_energy_wh,
                "start_time_seconds": start_time_seconds,
                "fuel_kind": fuel_kind,
                "min_reserve_bp": min_reserve_bp,
                "status": "registered",
                "created_by": actor,
                "note": note,
            },
            audit_action="blackstart.add",
            entity="blackstart_unit",
            detail=(
                f"{source_kind} {format_kw(cranking_power_w)} kW" f" on {asset_code} at {site_code}"
            ),
            present_row=lambda s, c: get_unit(s, c),
        )


def require_live_unit(store: Store, code: str) -> Row:
    """Unit row for new obligations; retired units take none."""
    unit = unit_row(store, code)
    if unit["status"] == "retired":
        raise ConflictError(f"black-start unit {code} is retired", code="unit_retired")
    return unit


def set_unit_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, UNIT_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "available":
            if row["asset_status"] == "decommissioned":
                raise ConflictError(
                    f"asset {row['asset_code']} is decommissioned;"
                    f" unit {code} cannot be available",
                    code="asset_decommissioned",
                )
            approved = store.fetch_one(
                "SELECT code FROM cranking_paths WHERE unit_id = ?"
                " AND status = 'approved' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if approved is None:
                raise ConflictError(
                    f"black-start unit {code} has no approved cranking"
                    " path; it cannot be available",
                    code="no_approved_path",
                )
        if target == "retired":
            blockers = (
                (
                    "SELECT restoration_steps.code AS code"
                    " FROM restoration_steps"
                    " JOIN restoration_sequences"
                    "   ON restoration_sequences.id"
                    "    = restoration_steps.sequence_id"
                    " WHERE restoration_steps.unit_id = ?"
                    " AND restoration_sequences.status"
                    "   IN ('approved','active')"
                    " AND restoration_steps.status"
                    "   IN ('pending','in_progress')"
                    " ORDER BY restoration_steps.code LIMIT 1",
                    "open restoration step",
                    "unit_in_sequence",
                ),
                (
                    "SELECT code FROM cranking_paths WHERE unit_id = ?"
                    " AND status = 'approved' ORDER BY code LIMIT 1",
                    "approved cranking path",
                    "unit_has_approved_path",
                ),
            )
            for sql, label, error in blockers:
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise ConflictError(
                        f"black-start unit {code} still has {label}"
                        f" {found['code']}; close it before retiring",
                        code=error,
                    )

    return entity.lifecycle_status(
        store,
        actor,
        table="blackstart_units",
        label="black-start unit",
        lookup=unit_row,
        code=code,
        target=target,
        transitions=UNIT_TRANSITIONS,
        audit_action="blackstart.status",
        entity="blackstart_unit",
        present_row=lambda s, c, _row: get_unit(s, c),
        guard=guard,
    )
