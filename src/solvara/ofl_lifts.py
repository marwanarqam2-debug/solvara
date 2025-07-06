"""Heavy lifts: one major component onto one turbine.

A lift states the component, its mass, the rigging mass hung below
the hook, the wind limit the lift plan allows and the forecast wind
for the day. Drafting refuses a gross load (component plus rigging)
above the base crane's capacity -- the crane that loads the vessel
is the binding constraint long before the turbine is reached.
Approval is second-person, on or before the lift date, with the
base active and the forecast inside the wind limit; completion only
follows approval. Gross load, crane utilisation, headroom and wind
margin derive from the stored integers, never from a typed figure.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import ofl_bases as bases
from solvara.ofl_staging import COMPONENT_KINDS
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive

LIFT_STATUSES = ("planned", "approved", "completed", "cancelled")
LIFT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("approved", "cancelled"),
    "approved": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
# No offshore lift plan sails past 25 m/s; beyond that the stated
# limit is a data-entry error, not a weather window.
MAX_WIND_LIMIT_MILLI_MS = 25_000

_SELECT = (
    "SELECT ofl_lifts.*, ofl_bases.code AS base_code,"
    " ofl_bases.status AS base_status,"
    " ofl_bases.crane_capacity_kg AS crane_capacity_kg,"
    " assets.code AS asset_code, assets.kind AS asset_kind"
    " FROM ofl_lifts"
    " JOIN ofl_bases ON ofl_bases.id = ofl_lifts.base_id"
    " JOIN assets ON assets.id = ofl_lifts.asset_id"
)
_SPEC: entity.Spec = (
    "code",
    ("base", "base_code"),
    "base_status",
    ("asset", "asset_code"),
    "asset_kind",
    "component_kind",
    "lift_on",
    "mass_kg",
    "rigging_kg",
    "wind_limit_milli_ms",
    entity.milli_field("wind_limit_ms", "wind_limit_milli_ms"),
    "forecast_wind_milli_ms",
    entity.milli_field("forecast_wind_ms", "forecast_wind_milli_ms"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
lift_row = entity.row_lookup(_SELECT, "ofl_lifts", "heavy lift", "ofl_lift_not_found")


def present_lift(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    gross = int(row["mass_kg"]) + int(row["rigging_kg"])
    capacity = int(row["crane_capacity_kg"])
    presented["gross_mass_kg"] = gross
    presented["crane_utilisation_bp"] = ratio_bp(gross, capacity)
    presented["crane_headroom_kg"] = capacity - gross
    presented["rigging_share_bp"] = ratio_bp(int(row["rigging_kg"]), gross)
    presented["wind_margin_milli_ms"] = int(row["wind_limit_milli_ms"]) - int(
        row["forecast_wind_milli_ms"]
    )
    presented["within_wind_limit"] = int(row["forecast_wind_milli_ms"]) <= int(
        row["wind_limit_milli_ms"]
    )
    return presented


get_lift = entity.derived_presenter(lift_row, present_lift)
list_lifts = entity.presenting_lister(
    "list_lifts",
    _SELECT,
    _SPEC,
    "ofl_lifts.lift_on, ofl_lifts.code",
    (
        ("base_code", "ofl_bases.code", validate.optional_code),
        ("asset_code", "assets.code", validate.optional_code),
        ("status", "ofl_lifts.status", validate.choice_filter(LIFT_STATUSES, "status")),
        (
            "component_kind",
            "ofl_lifts.component_kind",
            validate.choice_filter(COMPONENT_KINDS, "component_kind"),
        ),
    ),
    get_lift,
)


def add_lift(
    store: Store,
    actor: str,
    *,
    code: str,
    base_code: str,
    asset_code: str,
    component_kind: str,
    lift_on: str,
    mass_kg: int,
    rigging_kg: int,
    wind_limit_milli_ms: int,
    forecast_wind_milli_ms: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    asset_code = validate.require_code(asset_code, "asset")
    component_kind = validate.require_choice(component_kind, COMPONENT_KINDS, "component_kind")
    lift_day = parse_day(lift_on, "lift_on").isoformat()
    require_positive(mass_kg, "mass")
    require_non_negative(rigging_kg, "rigging")
    require_positive(wind_limit_milli_ms, "wind_limit")
    if wind_limit_milli_ms > MAX_WIND_LIMIT_MILLI_MS:
        raise errors.ValidationError(
            "wind limit must be at most 25 m/s", code="ofl_wind_limit_out_of_range"
        )
    require_non_negative(forecast_wind_milli_ms, "forecast_wind")
    note = validate.optional_text(note, "note")
    with store.transaction():
        base = bases.require_base(store, base_code)
        asset = store.fetch_one(
            "SELECT id, site_id, kind, status FROM assets WHERE code = ?",
            (asset_code,),
        )
        if asset is None:
            raise errors.NotFoundError(f"asset not found: {asset_code}", code="asset_not_found")
        if int(asset["site_id"]) != int(base["site_id"]):
            raise errors.ValidationError(
                f"asset {asset_code} is not at the site base {base_code} serves",
                code="ofl_asset_site_mismatch",
            )
        gross = mass_kg + rigging_kg
        if gross > int(base["crane_capacity_kg"]):
            raise errors.ValidationError(
                f"gross load {gross}kg exceeds the base crane"
                f" capacity of {base['crane_capacity_kg']}kg",
                code="ofl_gross_above_crane_capacity",
            )
        return entity.create_row(
            store,
            actor,
            table="ofl_lifts",
            label="heavy lift",
            values={
                "code": code,
                "base_id": base["id"],
                "asset_id": asset["id"],
                "component_kind": component_kind,
                "lift_on": lift_day,
                "mass_kg": mass_kg,
                "rigging_kg": rigging_kg,
                "wind_limit_milli_ms": wind_limit_milli_ms,
                "forecast_wind_milli_ms": forecast_wind_milli_ms,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ofllift.add",
            entity="ofl_lift",
            detail=f"{base_code} {component_kind} {gross}kg onto {asset_code} {lift_day}",
            present_row=lambda s, c: get_lift(s, c),
        )


def set_lift_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LIFT_STATUSES, "status")
    approved_on = day_or_today(on, "on") if target == "approved" else None
    if on is not None and target != "approved":
        parse_day(on, "on")
    with store.transaction():
        row: Row = lift_row(store, code)

        def guard() -> None:
            if target != "approved":
                return
            entity.require_second_person(
                row["created_by"],
                actor,
                "the person who planned the heavy lift cannot approve it",
            )
            if str(approved_on) > str(row["lift_on"]):
                raise errors.ValidationError(
                    "approval date follows lift_on", code="ofl_approved_after_lift"
                )
            if int(row["forecast_wind_milli_ms"]) > int(row["wind_limit_milli_ms"]):
                raise errors.ConflictError(
                    "forecast wind exceeds the lift plan wind limit",
                    code="ofl_forecast_above_wind_limit",
                )
            bases.require_base(store, str(row["base_code"]), active=True)

        extra: dict[str, object] = {}
        if target == "approved":
            extra = {"approved_by": actor, "approved_on": approved_on}
        entity.apply_status_change(
            store,
            actor,
            table="ofl_lifts",
            label="heavy lift",
            row=row,
            target=target,
            transitions=LIFT_TRANSITIONS,
            audit_action="ofllift.status",
            entity="ofl_lift",
            guard=guard,
            extra=extra,
        )
        return get_lift(store, code)
