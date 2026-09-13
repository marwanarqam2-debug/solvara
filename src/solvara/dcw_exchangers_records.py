"""Heat exchangers: the units that move hall heat into the loop.

Split from ``dcw_exchangers`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``dcw_exchangers``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store

EXCHANGER_KINDS = ("plate", "shell_tube", "air_coil")
EXCHANGER_STATUSES = ("registered", "approved", "decommissioned", "rejected")
EXCHANGER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "registered": ("approved", "rejected"),
    "approved": ("decommissioned", "rejected"),
    "decommissioned": (),
    "rejected": (),
}
RESULTS = ("pass", "fail")
GRADES = ("prime", "standard", "degraded")
# Prime band: (min effectiveness bp, max approach milli-degC,
# max pressure drop milli-bar) per kind. Plate packs approach
# closest; air coils never will.
PRIME_BAND = {
    "plate": (9_000, 3_000, 80_000),
    "shell_tube": (8_500, 5_000, 60_000),
    "air_coil": (8_000, 8_000, 40_000),
}
# Standard band: in service, but no longer prime.
STANDARD_BAND = {
    "plate": (8_000, 6_000, 150_000),
    "shell_tube": (7_500, 9_000, 120_000),
    "air_coil": (7_000, 12_000, 80_000),
}
# Service floors for the pass/fail result, kind-independent.
MIN_SERVICE_EFFECTIVENESS_BP = 7_500
MAX_SERVICE_PRESSURE_DROP_MILLI_BAR = 150_000

_SELECT = (
    "SELECT dcw_exchangers.*, dcw_plants.code AS plant_code,"
    " sites.code AS site_code"
    " FROM dcw_exchangers"
    " JOIN dcw_plants ON dcw_plants.id = dcw_exchangers.plant_id"
    " JOIN sites ON sites.id = dcw_plants.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "exchanger_ref",
    "exchanger_kind",
    "status",
    "installed_on",
    "rated_kw_milli",
    "effectiveness_bp",
    "approach_temp_milli_c",
    "pressure_drop_milli_bar",
    "grade",
    "result",
    "created_by",
    "approved_by",
    "approved_on",
    *entity.SPEC_TAIL,
)
exchanger_row = entity.row_lookup(
    _SELECT, "dcw_exchangers", "heat exchanger", "dcw_exchanger_not_found"
)


def _in_band(
    exchanger_kind: str,
    effectiveness_bp: int,
    approach_temp_milli_c: int,
    pressure_drop_milli_bar: int,
    band: dict[str, tuple[int, int, int]],
) -> bool:
    min_effectiveness, max_approach, max_drop = band[exchanger_kind]
    return (
        effectiveness_bp >= min_effectiveness
        and approach_temp_milli_c <= max_approach
        and pressure_drop_milli_bar <= max_drop
    )


def exchanger_grade(
    exchanger_kind: str,
    effectiveness_bp: int,
    approach_temp_milli_c: int,
    pressure_drop_milli_bar: int,
) -> str:
    """Prime/standard/degraded from the measured unit evidence."""
    kind = validate.require_choice(exchanger_kind, EXCHANGER_KINDS, "exchanger_kind")
    if _in_band(kind, effectiveness_bp, approach_temp_milli_c, pressure_drop_milli_bar, PRIME_BAND):
        return "prime"
    if _in_band(
        kind,
        effectiveness_bp,
        approach_temp_milli_c,
        pressure_drop_milli_bar,
        STANDARD_BAND,
    ):
        return "standard"
    return "degraded"


def derive_result(effectiveness_bp: int, pressure_drop_milli_bar: int) -> str:
    """Pass/fail against the service floors, compared exactly."""
    ok = (
        effectiveness_bp >= MIN_SERVICE_EFFECTIVENESS_BP
        and pressure_drop_milli_bar <= MAX_SERVICE_PRESSURE_DROP_MILLI_BAR
    )
    return "pass" if ok else "fail"


def run_totals(store: Store, exchanger_id: object) -> Row:
    """Delivery figures derived from the runs through the unit."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM dcw_runs"
            "   WHERE exchanger_id = ? AND status <> 'void') AS runs,"
            " (SELECT COUNT(*) FROM dcw_runs"
            "   WHERE exchanger_id = ? AND status = 'verified')"
            "   AS verified_runs,"
            " (SELECT COALESCE(SUM(recovered_energy_kwh_milli), 0)"
            "   FROM dcw_runs"
            "   WHERE exchanger_id = ? AND status = 'verified')"
            "   AS verified_recovered_kwh_milli,"
            " (SELECT MAX(ran_on) FROM dcw_runs"
            "   WHERE exchanger_id = ? AND status <> 'void')"
            "   AS last_run_on",
            (exchanger_id,) * 4,
        )
    )


def present_exchanger(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = run_totals(store, row["id"])
    presented.update(
        entity.int_totals(totals, "runs", "verified_runs", "verified_recovered_kwh_milli")
    )
    presented["last_run_on"] = totals["last_run_on"]
    presented["passed"] = row["result"] == "pass"
    return presented
