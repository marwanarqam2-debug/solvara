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

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import assets, entity, sites, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    format_kw,
    format_kwh,
    require_bp,
    require_positive,
)

from solvara.blackstart_records import (
    SOURCE_KINDS as SOURCE_KINDS,
    FUEL_KINDS as FUEL_KINDS,
    UNIT_STATUSES as UNIT_STATUSES,
    SOURCE_ASSET_KINDS as SOURCE_ASSET_KINDS,
    SOURCE_FUEL_KINDS as SOURCE_FUEL_KINDS,
    UNIT_TRANSITIONS as UNIT_TRANSITIONS,
    _UNIT_SELECT as _UNIT_SELECT,
    _UNIT_SPEC as _UNIT_SPEC,
    unit_row as unit_row,
    cranking_minutes as cranking_minutes,
    present_unit as present_unit,
    get_unit as get_unit,
)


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


require_live_unit = entity.status_guard(
    unit_row, "black-start unit", forbidden={"retired": ("unit_retired", "is retired")}
)


def _set_unit_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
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

    return guard


set_unit_status = entity.status_setter(
    UNIT_STATUSES,
    table="blackstart_units",
    label="black-start unit",
    lookup=unit_row,
    transitions=UNIT_TRANSITIONS,
    audit_action="blackstart.status",
    entity="blackstart_unit",
    get_one=get_unit,
    guard_factory=_set_unit_status_guard,
)
