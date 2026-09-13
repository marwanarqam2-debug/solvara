"""Temperature regimes and daily records.

Split from ``dh_ops`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``dh_ops``, which
import surface.
"""

from __future__ import annotations

from solvara import district_heat as dh
from solvara import entity, errors, validate
from solvara.dh_plans import ISOLATION_STATUSES as ISOLATION_STATUSES
from solvara.dh_plans import ISOLATION_TRANSITIONS as ISOLATION_TRANSITIONS
from solvara.dh_plans import PLAN_STATUSES as PLAN_STATUSES
from solvara.dh_plans import PLAN_TRANSITIONS as PLAN_TRANSITIONS
from solvara.dh_plans import add_isolation as add_isolation
from solvara.dh_plans import add_plan as add_plan
from solvara.dh_plans import get_isolation as get_isolation
from solvara.dh_plans import get_plan as get_plan
from solvara.dh_plans import isolation_row as isolation_row
from solvara.dh_plans import list_isolations as list_isolations
from solvara.dh_plans import list_plans as list_plans
from solvara.dh_plans import plan_row as plan_row
from solvara.dh_plans import present_isolation as present_isolation
from solvara.dh_plans import present_plan as present_plan
from solvara.dh_plans import set_isolation_status as set_isolation_status
from solvara.dh_plans import set_plan_status as set_plan_status
from solvara.entity_lifecycle import CONFIRMED_LOCKED_LIFECYCLE, CONFIRMED_LOCKED_STATUSES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day

REGIME_STATUSES = ("draft", "active", "retired")
REGIME_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
DAILY_STATUSES = CONFIRMED_LOCKED_STATUSES
DAILY_TRANSITIONS = CONFIRMED_LOCKED_LIFECYCLE

_REGIME_SELECT = (
    "SELECT dh_regimes.*, dh_networks.code AS network_code,"
    " dh_networks.status AS network_status FROM dh_regimes"
    " JOIN dh_networks ON dh_networks.id = dh_regimes.network_id"
)
_REGIME_SPEC: entity.Spec = (
    "code",
    ("network", "network_code"),
    "name",
    "season",
    "supply_tenths_c",
    entity.tenths_field("supply_c", "supply_tenths_c"),
    "return_tenths_c",
    entity.tenths_field("return_c", "return_tenths_c"),
    "effective_from",
    "effective_to",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
regime_row = entity.row_lookup(_REGIME_SELECT, "dh_regimes", "temperature regime")


def present_regime(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _REGIME_SPEC)
    presented["delta_tenths_c"] = int(row["supply_tenths_c"]) - int(row["return_tenths_c"])
    days = (
        parse_day(str(row["effective_to"]), "effective_to")
        - parse_day(str(row["effective_from"]), "effective_from")
    ).days
    presented["effective_days"] = days
    return presented


get_regime = entity.derived_presenter(regime_row, present_regime)
list_regimes = entity.presenting_lister(
    "list_regimes",
    _REGIME_SELECT,
    _REGIME_SPEC,
    "dh_regimes.effective_from, dh_regimes.code",
    (
        ("network_code", "dh_networks.code", validate.optional_code),
        ("status", "dh_regimes.status", validate.choice_filter(REGIME_STATUSES, "status")),
        ("season", "dh_regimes.season", validate.choice_filter(dh.SEASONS, "season")),
    ),
    get_regime,
)


def add_regime(
    store: Store,
    actor: str,
    *,
    code: str,
    network_code: str,
    name: str,
    season: str,
    supply_tenths_c: int,
    return_tenths_c: int,
    effective_from: str,
    effective_to: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    season = validate.require_choice(season, dh.SEASONS, "season")
    dh.require_temps(supply_tenths_c, return_tenths_c, 50)
    start = parse_day(effective_from, "effective_from")
    end = parse_day(effective_to, "effective_to")
    if end <= start:
        raise errors.ValidationError(
            f"effective_to {end} must follow effective_from {start}", code="bad_period"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        network = dh.require_live_network(store, network_code)
        dh.require_within_design(network, supply_tenths_c, return_tenths_c)
        return entity.create_row(
            store,
            actor,
            table="dh_regimes",
            label="temperature regime",
            values={
                "code": code,
                "network_id": network["id"],
                "name": name,
                "season": season,
                "supply_tenths_c": supply_tenths_c,
                "return_tenths_c": return_tenths_c,
                "effective_from": start.isoformat(),
                "effective_to": end.isoformat(),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="dhregime.add",
            entity="dh_regime",
            detail=f"{season} regime on {network_code}",
            present_row=lambda s, c: get_regime(s, c),
        )
