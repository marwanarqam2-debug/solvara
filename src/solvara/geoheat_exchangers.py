"""Heat exchangers on a direct-use production well.

Split from geoheat_wells at the exchanger seam: exchangers may
not together claim more than the well's derived thermal
capacity, and their approach temperature must hold at both
ends, so a nameplate cannot promise heat the brine cannot
deliver. Wells themselves stay in geoheat_wells.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.entity_lifecycle import PLANNED_ACTIVE_LIFECYCLE
from solvara.geoheat_wells import check_temp, require_live_well, thermal_capacity_w
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_positive

EXCHANGER_KINDS = ("plate", "shell_tube", "spiral", "downhole")
EXCHANGER_STATUSES = entity.PLANNED_STATUSES
EXCHANGER_TRANSITIONS = PLANNED_ACTIVE_LIFECYCLE

_EXCHANGER_SELECT = (
    "SELECT gh_exchangers.*, gh_wells.code AS well_code,"
    " gh_wells.status AS well_status, gh_wells.kind AS well_kind,"
    " sites.code AS site_code FROM gh_exchangers"
    " JOIN gh_wells ON gh_wells.id = gh_exchangers.well_id"
    " JOIN sites ON sites.id = gh_wells.site_id"
)
_EXCHANGER_SPEC: entity.Spec = (
    "code",
    ("well", "well_code"),
    ("site", "site_code"),
    "name",
    "kind",
    "rated_thermal_w",
    entity.kw_field("rated_thermal_kw", "rated_thermal_w"),
    "primary_in_tenths_c",
    entity.tenths_field("primary_in_c", "primary_in_tenths_c"),
    "primary_out_tenths_c",
    entity.tenths_field("primary_out_c", "primary_out_tenths_c"),
    "secondary_in_tenths_c",
    entity.tenths_field("secondary_in_c", "secondary_in_tenths_c"),
    "secondary_out_tenths_c",
    entity.tenths_field("secondary_out_c", "secondary_out_tenths_c"),
    "approach_tenths_c",
    entity.tenths_field("approach_c", "approach_tenths_c"),
    "efficiency_bp",
    entity.bp_field("efficiency_percent", "efficiency_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
exchanger_row = entity.row_lookup(_EXCHANGER_SELECT, "gh_exchangers", "heat exchanger")
require_live_exchanger = entity.status_guard(
    exchanger_row,
    "heat exchanger",
    forbidden={"retired": ("exchanger_retired", "is retired")},
)
require_active_exchanger = entity.status_guard(
    exchanger_row,
    "heat exchanger",
    forbidden={"retired": ("exchanger_retired", "is retired")},
    required=("active", "exchanger_not_active", "; this needs an active exchanger"),
)


def present_exchanger(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _EXCHANGER_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM gh_loads WHERE exchanger_id = ?"
            "   AND status != 'retired') AS loads,"
            " (SELECT COUNT(*) FROM gh_loads WHERE exchanger_id = ?"
            "   AND status = 'active') AS active_loads,"
            " (SELECT COALESCE(MAX(peak_thermal_w), 0) FROM gh_loads"
            "   WHERE exchanger_id = ? AND status = 'active') AS peak_w,"
            " (SELECT COALESCE(SUM(contracted_thermal_w), 0)"
            "   FROM gh_contracts JOIN gh_loads"
            "   ON gh_loads.id = gh_contracts.load_id"
            "   WHERE gh_loads.exchanger_id = ?"
            "   AND gh_contracts.status = 'active') AS contracted_w",
            (row["id"],) * 4,
        )
    )
    presented.update(entity.int_totals(totals, "loads", "active_loads"))
    presented["largest_active_peak_w"] = int(totals["peak_w"])
    presented["active_contracted_w"] = int(totals["contracted_w"])
    presented["hot_end_approach_tenths_c"] = int(row["primary_in_tenths_c"]) - int(
        row["secondary_out_tenths_c"]
    )
    presented["cold_end_approach_tenths_c"] = int(row["primary_out_tenths_c"]) - int(
        row["secondary_in_tenths_c"]
    )
    presented["primary_drop_tenths_c"] = int(row["primary_in_tenths_c"]) - int(
        row["primary_out_tenths_c"]
    )
    presented["secondary_rise_tenths_c"] = int(row["secondary_out_tenths_c"]) - int(
        row["secondary_in_tenths_c"]
    )
    return presented


get_exchanger = entity.derived_presenter(exchanger_row, present_exchanger)
list_exchangers = entity.presenting_lister(
    "list_exchangers",
    _EXCHANGER_SELECT,
    _EXCHANGER_SPEC,
    "gh_exchangers.code",
    (
        ("well_code", "gh_wells.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "gh_exchangers.status",
            validate.choice_filter(EXCHANGER_STATUSES, "status"),
        ),
        ("kind", "gh_exchangers.kind", validate.choice_filter(EXCHANGER_KINDS, "kind")),
    ),
    get_exchanger,
)


def add_exchanger(
    store: Store,
    actor: str,
    *,
    code: str,
    well_code: str,
    name: str,
    kind: str,
    rated_thermal_w: int,
    primary_in_tenths_c: int,
    primary_out_tenths_c: int,
    secondary_in_tenths_c: int,
    secondary_out_tenths_c: int,
    approach_tenths_c: int,
    efficiency_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, EXCHANGER_KINDS, "kind")
    require_positive(rated_thermal_w, "rated_thermal")
    for value, field in (
        (primary_in_tenths_c, "primary_in"),
        (primary_out_tenths_c, "primary_out"),
        (secondary_in_tenths_c, "secondary_in"),
        (secondary_out_tenths_c, "secondary_out"),
    ):
        check_temp(value, field)
    if primary_out_tenths_c >= primary_in_tenths_c:
        raise errors.ValidationError(
            "primary_out must be below primary_in", code="primary_not_cooled"
        )
    if secondary_out_tenths_c <= secondary_in_tenths_c:
        raise errors.ValidationError(
            "secondary_out must exceed secondary_in", code="secondary_not_heated"
        )
    require_positive(approach_tenths_c, "approach")
    if primary_in_tenths_c - secondary_out_tenths_c < approach_tenths_c:
        raise errors.ValidationError(
            "hot-end approach is below the declared approach temperature",
            code="approach_too_small",
        )
    if primary_out_tenths_c - secondary_in_tenths_c < approach_tenths_c:
        raise errors.ValidationError(
            "cold-end approach is below the declared approach temperature",
            code="approach_too_small",
        )
    if not 5000 <= efficiency_bp <= 10000:
        raise errors.ValidationError(
            "efficiency must be between 50% and 100%", code="efficiency_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        well = require_live_well(store, well_code)
        if well["kind"] != "production":
            raise errors.ConflictError(
                f"direct-use well {well_code} is a {well['kind']} well;"
                " exchangers sit on production wells",
                code="well_not_production",
            )
        if primary_in_tenths_c > int(well["wellhead_temp_tenths_c"]):
            raise errors.ValidationError(
                "primary_in exceeds the wellhead temperature",
                code="primary_in_exceeds_wellhead",
            )
        claimed = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(rated_thermal_w), 0) AS w FROM gh_exchangers"
                " WHERE well_id = ? AND status != 'retired'",
                (well["id"],),
            )
        )
        capacity = thermal_capacity_w(well)
        if int(claimed["w"]) + rated_thermal_w > capacity:
            raise errors.ValidationError(
                f"exchangers on {well_code} would claim"
                f" {int(claimed['w']) + rated_thermal_w} W past its derived"
                f" capacity {capacity} W",
                code="exchanger_capacity_exceeds_well",
            )
        return entity.create_row(
            store,
            actor,
            table="gh_exchangers",
            label="heat exchanger",
            values={
                "code": code,
                "well_id": well["id"],
                "name": name,
                "kind": kind,
                "rated_thermal_w": rated_thermal_w,
                "primary_in_tenths_c": primary_in_tenths_c,
                "primary_out_tenths_c": primary_out_tenths_c,
                "secondary_in_tenths_c": secondary_in_tenths_c,
                "secondary_out_tenths_c": secondary_out_tenths_c,
                "approach_tenths_c": approach_tenths_c,
                "efficiency_bp": efficiency_bp,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="ghexchanger.add",
            entity="gh_exchanger",
            detail=f"{kind} exchanger on {well_code}",
            present_row=lambda s, c: get_exchanger(s, c),
        )


def _exchanger_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["well_status"] != "active":
            raise errors.ConflictError(
                f"heat exchanger {code} well is {row['well_status']};"
                " activation needs an active well",
                code="well_not_active",
            )
        if target == "retired":
            live = store.fetch_one(
                "SELECT code FROM gh_loads WHERE exchanger_id = ?"
                " AND status != 'retired' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"heat exchanger {code} still has live load {live['code']}",
                    code="exchanger_loads_live",
                )

    return guard


set_exchanger_status = entity.status_setter(
    EXCHANGER_STATUSES,
    table="gh_exchangers",
    label="heat exchanger",
    lookup=exchanger_row,
    transitions=EXCHANGER_TRANSITIONS,
    audit_action="ghexchanger.status",
    entity="gh_exchanger",
    get_one=get_exchanger,
    guard_factory=_exchanger_guard,
)
