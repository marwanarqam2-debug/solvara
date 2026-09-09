"""Recovery plants: where a data hall's waste heat is captured.

Split from ``dcw_plants`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``dcw_plants``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store

SOURCE_KINDS = ("crac_air", "liquid_loop", "immersion")
SINK_KINDS = ("greenhouse", "aquaculture", "process_preheat", "absorption_cooling")
PLANT_STATUSES = ("draft", "active", "suspended", "retired")
PLANT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Largest recovery power each source credibly captures,
# milli-kW: air-side coils skim a hall, immersion captures
# nearly the whole IT load of a large hall.
MAX_RATED_KW_MILLI = {
    "crac_air": 20_000_000,
    "liquid_loop": 100_000_000,
    "immersion": 200_000_000,
}
# Largest loop flow each source credibly circulates, milli-l/s.
MAX_FLOW_L_S_MILLI = {
    "crac_air": 200_000,
    "liquid_loop": 1_000_000,
    "immersion": 2_000_000,
}
# Hottest supply temperature each source credibly promises,
# milli-degC: CRAC return air is tepid, immersion fluid is not.
MAX_SUPPLY_PROMISE_MILLI_C = {
    "crac_air": 45_000,
    "liquid_loop": 60_000,
    "immersion": 65_000,
}
# Smallest recovered share of IT load each source must promise,
# bp: the hotter and more contained the source, the more of
# its heat a recovery plant is expected to capture.
MIN_EFFICIENCY_PROMISE_BP = {
    "crac_air": 2_000,
    "liquid_loop": 4_000,
    "immersion": 5_000,
}

_SELECT = (
    "SELECT dcw_plants.*, sites.code AS site_code"
    " FROM dcw_plants"
    " JOIN sites ON sites.id = dcw_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "hall_ref",
    "plant_ref",
    "source_kind",
    "sink_kind",
    "status",
    "commissioned_on",
    "rated_recovery_kw_milli",
    "max_flow_l_s_milli",
    "min_supply_temp_milli_c",
    "max_return_temp_milli_c",
    "min_efficiency_bp",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
plant_row = entity.row_lookup(_SELECT, "dcw_plants", "recovery plant", "dcw_plant_not_found")
require_range = validate.range_checker("dcw")


def rated_cap_kw_milli(source_kind: str) -> int:
    """Largest recovery power the source credibly captures."""
    return MAX_RATED_KW_MILLI[validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")]


def flow_cap_l_s_milli(source_kind: str) -> int:
    """Largest loop flow the source credibly circulates."""
    return MAX_FLOW_L_S_MILLI[validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")]


def supply_promise_cap_milli_c(source_kind: str) -> int:
    """Hottest supply temperature the source credibly promises."""
    return MAX_SUPPLY_PROMISE_MILLI_C[
        validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")
    ]


def efficiency_promise_floor_bp(source_kind: str) -> int:
    """Smallest recovered share the source must promise, bp."""
    return MIN_EFFICIENCY_PROMISE_BP[
        validate.require_choice(source_kind, SOURCE_KINDS, "source_kind")
    ]


def plant_totals(store: Store, plant_id: object) -> Row:
    """Child-record figures derived from exchanger, run, check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dcw_exchangers"
            "   WHERE plant_id = ? AND status = 'approved')"
            "   AS approved_exchangers,"
            " (SELECT COUNT(*) FROM dcw_exchangers"
            "   WHERE plant_id = ? AND status <> 'rejected')"
            "   AS exchangers,"
            " (SELECT COUNT(*) FROM dcw_runs"
            "   WHERE plant_id = ? AND status <> 'void')"
            "   AS runs,"
            " (SELECT COUNT(*) FROM dcw_runs"
            "   WHERE plant_id = ? AND status = 'verified')"
            "   AS verified_runs,"
            " (SELECT COUNT(*) FROM dcw_runs"
            "   WHERE plant_id = ? AND status = 'recorded')"
            "   AS unverified_runs,"
            " (SELECT COALESCE(SUM(recovered_energy_kwh_milli), 0)"
            "   FROM dcw_runs"
            "   WHERE plant_id = ? AND status = 'verified')"
            "   AS verified_recovered_kwh_milli,"
            " (SELECT COUNT(*) FROM dcw_runs"
            "   WHERE plant_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_runs,"
            " (SELECT MAX(ran_on) FROM dcw_runs"
            "   WHERE plant_id = ? AND status <> 'void')"
            "   AS last_run_on,"
            " (SELECT COUNT(*) FROM dcw_water_checks"
            "   WHERE plant_id = ? AND status <> 'void')"
            "   AS water_checks,"
            " (SELECT COUNT(*) FROM dcw_water_checks"
            "   WHERE plant_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM dcw_water_checks"
            "   WHERE plant_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (plant_id,) * 11,
        )
    )


def present_plant(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = plant_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "approved_exchangers",
            "exchangers",
            "runs",
            "verified_runs",
            "unverified_runs",
            "verified_recovered_kwh_milli",
            "failed_runs",
            "water_checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_run_on"] = totals["last_run_on"]
    presented["unverified_count"] = int(totals["unverified_runs"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_plant = entity.derived_presenter(plant_row, present_plant)
