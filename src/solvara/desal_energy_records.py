"""Energy coupling, daily production and water offtake.

Split from ``desal_energy`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``desal_energy``, which
import surface.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.desal_plants import (
    GEAR_STATUSES,
    GEAR_TRANSITIONS,
    require_live_plant,
)
from solvara.entity_lifecycle import CONFIRMED_LOCKED_LIFECYCLE, CONFIRMED_LOCKED_STATUSES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_positive

LINK_SOURCES = ("solar_pv", "wind", "csp", "battery", "grid", "hybrid")
PRODUCTION_STATUSES = CONFIRMED_LOCKED_STATUSES
PRODUCTION_TRANSITIONS = CONFIRMED_LOCKED_LIFECYCLE

_LINK_SELECT = (
    "SELECT des_energy_links.*, des_plants.code AS plant_code,"
    " des_plants.status AS plant_status FROM des_energy_links"
    " JOIN des_plants ON des_plants.id = des_energy_links.plant_id"
)
_LINK_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    "name",
    "source",
    "contracted_power_w",
    entity.kw_field("contracted_power_kw", "contracted_power_w"),
    "max_daily_energy_wh",
    entity.kwh_field("max_daily_energy_kwh", "max_daily_energy_wh"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
link_row = entity.row_lookup(_LINK_SELECT, "des_energy_links", "energy link")
require_active_link = entity.status_guard(
    link_row,
    "energy link",
    forbidden={"retired": ("link_retired", "is retired")},
    required=("active", "link_not_active", "; this needs an active energy link"),
)


def present_link(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LINK_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS days,"
            " COALESCE(SUM(energy_wh), 0) AS energy,"
            " COALESCE(SUM(renewable_wh), 0) AS renewable"
            " FROM des_production WHERE energy_link_id = ?"
            " AND status IN ('confirmed','locked')",
            (row["id"],),
        )
    )
    presented["confirmed_days"] = int(totals["days"])
    presented["confirmed_energy_wh"] = int(totals["energy"])
    presented["confirmed_renewable_wh"] = int(totals["renewable"])
    presented["renewable_share_bp"] = ratio_bp(int(totals["renewable"]), int(totals["energy"]))
    return presented


get_link = entity.derived_presenter(link_row, present_link)
list_links = entity.presenting_lister(
    "list_links",
    _LINK_SELECT,
    _LINK_SPEC,
    "des_energy_links.code",
    (
        ("plant_code", "des_plants.code", validate.optional_code),
        (
            "status",
            "des_energy_links.status",
            validate.choice_filter(GEAR_STATUSES, "status"),
        ),
        ("source", "des_energy_links.source", validate.choice_filter(LINK_SOURCES, "source")),
    ),
    get_link,
)


def add_link(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    name: str,
    source: str,
    contracted_power_w: int,
    max_daily_energy_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    source = validate.require_choice(source, LINK_SOURCES, "source")
    require_positive(contracted_power_w, "contracted_power")
    require_positive(max_daily_energy_wh, "max_daily_energy")
    if max_daily_energy_wh > contracted_power_w * 24:
        raise errors.ValidationError(
            "max_daily_energy exceeds one day at contracted power",
            code="daily_energy_exceeds_power",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        return entity.create_row(
            store,
            actor,
            table="des_energy_links",
            label="energy link",
            values={
                "code": code,
                "plant_id": plant["id"],
                "name": name,
                "source": source,
                "contracted_power_w": contracted_power_w,
                "max_daily_energy_wh": max_daily_energy_wh,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="deslink.add",
            entity="des_energy_link",
            detail=f"{name} on {plant_code}",
            present_row=lambda s, c: get_link(s, c),
        )


def _link_guard(_store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] != "active":
            raise errors.ConflictError(
                f"desalination plant {row['plant_code']} is"
                f" {row['plant_status']}; energy link {code} activates"
                " only on an active plant",
                code="plant_not_active",
            )

    return guard


set_link_status = entity.status_setter(
    GEAR_STATUSES,
    table="des_energy_links",
    label="energy link",
    lookup=link_row,
    transitions=GEAR_TRANSITIONS,
    audit_action="deslink.status",
    entity="des_energy_link",
    get_one=get_link,
    guard_factory=_link_guard,
)
