"""Geothermal direct-use wells and heat exchangers.

A production well's usable thermal capacity is derived, never
declared: maximum flow times the specific heat of water times the
design temperature drop from wellhead to return. Exchangers on a
well may not together claim more than that capacity, and their
approach temperature must hold at both ends, so a nameplate cannot
promise heat the brine cannot deliver. Reinjection and observation
wells carry no exchangers. Nothing is clamped: a design outside
the physics is refused whole with a typed error.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_positive

WELL_KINDS = ("production", "reinjection", "observation")
WELL_STATUSES = ("planned", "active", "maintenance", "retired")
WELL_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE
EXCHANGER_KINDS = ("plate", "shell_tube", "spiral", "downhole")
EXCHANGER_STATUSES = WELL_STATUSES
EXCHANGER_TRANSITIONS = entity.PLANNED_ACTIVE_LIFECYCLE

# Specific heat of water, J/(kg*K); capacity W = kg/s * cp * delta K.
_CP_J_PER_KG_K = 4186

_WELL_SELECT = (
    "SELECT gh_wells.*, sites.code AS site_code,"
    " sites.status AS site_status FROM gh_wells"
    " JOIN sites ON sites.id = gh_wells.site_id"
)
_WELL_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "kind",
    "depth_milli_m",
    entity.milli_field("depth_m", "depth_milli_m"),
    "wellhead_temp_tenths_c",
    entity.tenths_field("wellhead_temp_c", "wellhead_temp_tenths_c"),
    "design_return_tenths_c",
    entity.tenths_field("design_return_c", "design_return_tenths_c"),
    "max_flow_milli_kg_s",
    entity.milli_field("max_flow_kg_s", "max_flow_milli_kg_s"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
well_row = entity.row_lookup(_WELL_SELECT, "gh_wells", "direct-use well")
require_live_well = entity.status_guard(
    well_row,
    "direct-use well",
    forbidden={"retired": ("well_retired", "is retired")},
)
require_active_well = entity.status_guard(
    well_row,
    "direct-use well",
    forbidden={"retired": ("well_retired", "is retired")},
    required=("active", "well_not_active", "; this needs an active well"),
)


def thermal_capacity_w(row: Row) -> int:
    """Derived capacity: flow * cp * (wellhead - design return), floored."""
    delta_tenths = int(row["wellhead_temp_tenths_c"]) - int(row["design_return_tenths_c"])
    return int(row["max_flow_milli_kg_s"]) * _CP_J_PER_KG_K * delta_tenths // 10_000


def _check_temp(value: int, field: str) -> None:
    if not 0 <= value <= 2500:
        raise errors.ValidationError(
            f"{field} must be between 0 and 250.0 C", code="temperature_out_of_range"
        )


def present_well(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _WELL_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM gh_exchangers WHERE well_id = ?"
            "   AND status != 'retired') AS exchangers,"
            " (SELECT COUNT(*) FROM gh_exchangers WHERE well_id = ?"
            "   AND status = 'active') AS active_exchangers,"
            " (SELECT COALESCE(SUM(rated_thermal_w), 0) FROM gh_exchangers"
            "   WHERE well_id = ? AND status != 'retired') AS rated_w,"
            " (SELECT COUNT(*) FROM gh_loads JOIN gh_exchangers"
            "   ON gh_exchangers.id = gh_loads.exchanger_id"
            "   WHERE gh_exchangers.well_id = ?"
            "   AND gh_loads.status = 'active') AS active_loads,"
            " (SELECT COALESCE(SUM(volume_milli_m3), 0) FROM gh_reinjections"
            "   WHERE well_id = ? AND status = 'verified') AS reinjected,"
            " (SELECT COUNT(*) FROM gh_scaling_samples WHERE well_id = ?"
            "   AND status = 'verified'"
            "   AND scaling_index_milli >= 500) AS serious_scaling",
            (row["id"],) * 6,
        )
    )
    presented.update(
        entity.int_totals(
            totals, "exchangers", "active_exchangers", "active_loads", "serious_scaling"
        )
    )
    capacity = thermal_capacity_w(row)
    rated = int(totals["rated_w"])
    presented["thermal_capacity_w"] = capacity
    presented["exchanger_rated_w"] = rated
    presented["capacity_headroom_w"] = capacity - rated
    presented["capacity_claimed_bp"] = ratio_bp(rated, capacity)
    presented["verified_reinjected_milli_m3"] = int(totals["reinjected"])
    latest = store.fetch_one(
        "SELECT scaling_index_milli, sampled_on FROM gh_scaling_samples"
        " WHERE well_id = ? AND status = 'verified'"
        " ORDER BY sampled_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["latest_scaling_index_milli"] = (
        None if latest is None else int(latest["scaling_index_milli"])
    )
    presented["latest_scaling_on"] = None if latest is None else latest["sampled_on"]
    return presented


get_well = entity.derived_presenter(well_row, present_well)
list_wells = entity.presenting_lister(
    "list_wells",
    _WELL_SELECT,
    _WELL_SPEC,
    "gh_wells.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "gh_wells.status", validate.choice_filter(WELL_STATUSES, "status")),
        ("kind", "gh_wells.kind", validate.choice_filter(WELL_KINDS, "kind")),
    ),
    get_well,
)


def add_well(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    kind: str,
    depth_milli_m: int,
    wellhead_temp_tenths_c: int,
    design_return_tenths_c: int,
    max_flow_milli_kg_s: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, WELL_KINDS, "kind")
    require_positive(depth_milli_m, "depth")
    _check_temp(wellhead_temp_tenths_c, "wellhead_temp")
    _check_temp(design_return_tenths_c, "design_return")
    if design_return_tenths_c >= wellhead_temp_tenths_c:
        raise errors.ValidationError(
            "design_return must be below wellhead_temp", code="return_not_below_wellhead"
        )
    if kind == "production" and wellhead_temp_tenths_c < 300:
        raise errors.ValidationError(
            "a production well needs a wellhead temperature of at least 30.0 C",
            code="wellhead_too_cold",
        )
    require_positive(max_flow_milli_kg_s, "max_flow")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="gh_wells",
            label="direct-use well",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "kind": kind,
                "depth_milli_m": depth_milli_m,
                "wellhead_temp_tenths_c": wellhead_temp_tenths_c,
                "design_return_tenths_c": design_return_tenths_c,
                "max_flow_milli_kg_s": max_flow_milli_kg_s,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ghwell.add",
            entity="gh_well",
            detail=f"{kind} well on {site_code}",
            present_row=lambda s, c: get_well(s, c),
        )


def _well_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["site_status"] == "decommissioned":
            raise errors.ConflictError(
                f"direct-use well {code} site is decommissioned", code="site_closed"
            )
        if target == "retired":
            live = store.fetch_one(
                "SELECT code FROM gh_exchangers WHERE well_id = ?"
                " AND status != 'retired' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"direct-use well {code} still has live exchanger {live['code']}",
                    code="well_exchangers_live",
                )

    return guard


set_well_status = entity.status_setter(
    WELL_STATUSES,
    table="gh_wells",
    label="direct-use well",
    lookup=well_row,
    transitions=WELL_TRANSITIONS,
    audit_action="ghwell.status",
    entity="gh_well",
    get_one=get_well,
    guard_factory=_well_guard,
)
