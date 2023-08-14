"""Cranking paths: switching routes for black-start power.

A cranking path carries a unit's power to station service, a feeder
or a transformer. Paths are drafted, then approved by a second
person; approval is refused while the path, after its stated
losses, cannot carry the unit's full cranking power, so an approved
path is always a route that can actually crank. Suspension takes an
approved path out of service without losing its approval record.
"""

from __future__ import annotations

from solvara import assets, blackstart, entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import (
    format_kw,
    format_milliunits,
    half_up_div,
    ratio_bp,
    require_positive,
)

PATH_KINDS = (
    "aux_supply",
    "station_service",
    "feeder_energisation",
    "transformer_energisation",
    "other",
)
PATH_STATUSES = ("draft", "approved", "suspended", "retired")
PATH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("suspended", "retired"),
    "suspended": ("approved", "retired"),
    "retired": (),
}


_PATH_SELECT = (
    "SELECT cranking_paths.*, blackstart_units.code AS unit_code,"
    " blackstart_units.cranking_power_w AS unit_cranking_power_w,"
    " sites.code AS site_code, target.code AS target_asset_code,"
    " target_site.code AS target_site_code FROM cranking_paths"
    " JOIN blackstart_units"
    "   ON blackstart_units.id = cranking_paths.unit_id"
    " JOIN sites ON sites.id = blackstart_units.site_id"
    " LEFT JOIN assets AS target"
    "   ON target.id = cranking_paths.target_asset_id"
    " LEFT JOIN sites AS target_site ON target_site.id = target.site_id"
)
_PATH_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    ("target_asset", "target_asset_code"),
    ("target_site", "target_site_code"),
    "path_kind",
    "voltage_kv_milli",
    entity.milli_field("voltage_kv", "voltage_kv_milli"),
    "max_load_w",
    entity.kw_field("max_load_kw", "max_load_w"),
    "losses_bp",
    entity.bp_field("losses_percent", "losses_bp"),
    "switching_steps",
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
path_row = entity.row_lookup(_PATH_SELECT, "cranking_paths", "cranking path")


def delivered_power_w(max_load_w: int, losses_bp: int) -> int:
    """Power delivered at the far end after path losses, half-up."""
    return half_up_div(max_load_w * (10_000 - losses_bp), 10_000)


def present_path(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PATH_SPEC)
    delivered = delivered_power_w(int(row["max_load_w"]), int(row["losses_bp"]))
    cranking = int(row["unit_cranking_power_w"])
    presented["unit_cranking_power_w"] = cranking
    presented["delivered_power_w"] = delivered
    presented["delivered_kw"] = format_kw(delivered)
    presented["headroom_w"] = delivered - cranking
    presented["carries_cranking_power"] = delivered >= cranking
    presented["utilisation_bp"] = ratio_bp(cranking, delivered) if delivered else None
    return presented


get_path = entity.derived_presenter(path_row, present_path)

list_paths = entity.presenting_lister(
    "list_paths",
    _PATH_SELECT,
    _PATH_SPEC,
    "cranking_paths.code",
    (
        ("unit_code", "blackstart_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "cranking_paths.status", validate.choice_filter(PATH_STATUSES, "status")),
        (
            "path_kind",
            "cranking_paths.path_kind",
            validate.choice_filter(PATH_KINDS, "path_kind"),
        ),
    ),
    get_path,
)


def add_path(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    path_kind: str,
    voltage_kv_milli: int,
    max_load_w: int,
    losses_bp: int = 0,
    switching_steps: int = 1,
    target_asset_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    path_kind = validate.require_choice(path_kind, PATH_KINDS, "path_kind")
    require_positive(voltage_kv_milli, "voltage_kv")
    require_positive(max_load_w, "max_load")
    if not 0 <= losses_bp <= 9_999:
        raise ValidationError("losses must be 0%..<100%", code="losses_out_of_range")
    if not 1 <= switching_steps <= 100:
        raise ValidationError("switching_steps must be 1..100", code="switching_steps_out_of_range")
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = blackstart.require_live_unit(store, unit_code)
        target_id: int | None = None
        if target_asset_code is not None:
            target = assets.get_asset_row(store, target_asset_code)
            if int(target["id"]) == int(unit["asset_id"]):
                raise ValidationError(
                    "a cranking path cannot target its own unit asset",
                    code="path_targets_own_asset",
                )
            if target["status"] == "decommissioned":
                raise ConflictError(
                    f"target asset {target_asset_code} is decommissioned",
                    code="asset_decommissioned",
                )
            target_id = int(target["id"])
        return entity.create_row(
            store,
            actor,
            table="cranking_paths",
            label="cranking path",
            values={
                "code": code,
                "unit_id": unit["id"],
                "target_asset_id": target_id,
                "path_kind": path_kind,
                "voltage_kv_milli": voltage_kv_milli,
                "max_load_w": max_load_w,
                "losses_bp": losses_bp,
                "switching_steps": switching_steps,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="crankpath.add",
            entity="cranking_path",
            detail=(
                f"{path_kind} {format_milliunits(voltage_kv_milli)} kV"
                f" up to {format_kw(max_load_w)} kW for {unit_code}"
            ),
            present_row=lambda s, c: get_path(s, c),
        )


def set_path_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> approved (second person, carries cranking) -> suspended."""
    target = validate.require_choice(status, PATH_STATUSES, "status")
    day = parse_day(on, "approved_on").isoformat() if on else None
    with store.transaction():
        row = path_row(store, code)
        entity.check_transition("cranking path", code, str(row["status"]), target, PATH_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "approved":
            unit = blackstart.unit_row(store, str(row["unit_code"]))
            if unit["status"] == "retired":
                raise ConflictError(
                    f"black-start unit {row['unit_code']} is retired",
                    code="unit_retired",
                )
            if row["status"] == "draft":
                entity.require_second_person(
                    row["created_by"],
                    actor,
                    f"cranking path {code} was drafted by {actor};"
                    " a second person must approve it",
                )
                extra = {
                    "approved_by": actor,
                    "approved_on": day or now_utc().date().isoformat(),
                }
            delivered = delivered_power_w(int(row["max_load_w"]), int(row["losses_bp"]))
            cranking = int(row["unit_cranking_power_w"])
            if delivered < cranking:
                raise ConflictError(
                    f"cranking path {code} delivers"
                    f" {format_kw(delivered)} kW after losses against"
                    f" {format_kw(cranking)} kW of cranking power;"
                    " it cannot be approved",
                    code="path_undersized",
                )
        entity.apply_status_change(
            store,
            actor,
            table="cranking_paths",
            label="cranking path",
            row=row,
            target=target,
            transitions=PATH_TRANSITIONS,
            audit_action="crankpath.status",
            entity="cranking_path",
            extra=extra,
        )
        return get_path(store, code)
