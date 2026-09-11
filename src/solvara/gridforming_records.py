"""Grid-forming inverters and synthetic-inertia tuning.

Split from ``gridforming`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``gridforming``, which
import surface.
"""

from __future__ import annotations

from solvara import validate
from solvara.entity import SPEC_TAIL, presenting_lister, require_written, row_lookup
from solvara.entity_lifecycle import (
    DRAFT_ACTIVE_LIFECYCLE,
    DRAFT_ACTIVE_STATUSES,
    RECORDED_VERIFIED_LIFECYCLE,
    RECORDED_VERIFIED_STATUSES,
)
from solvara.entity_present import Spec, bp_field, derived_presenter, kw_field, milli_field, present
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import half_up_div, ratio_bp

CONTROL_MODES = (
    "droop",
    "virtual_synchronous_machine",
    "virtual_oscillator",
    "matching_control",
)
UNIT_STATUSES = DRAFT_ACTIVE_STATUSES
UNIT_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
TEST_KINDS = ("inertia_step", "droop", "voltage", "fault_current", "island_transition")
TEST_STATUSES = RECORDED_VERIFIED_STATUSES
TEST_TRANSITIONS = RECORDED_VERIFIED_LIFECYCLE
# Measured tuning may drift this far from the declared settings
# before the unit is selling a number it does not hold.
TOLERANCE_BP = 1000
# A tuning response slower than this is not inertia, whatever the
# measured constant says: the first swing is already over.
MAX_TEST_RESPONSE_MS = 500


def kinetic_energy_ws(rated_w: int, inertia_milli_s: int) -> int:
    """Stored-energy equivalent ``H * S`` in watt-seconds."""
    return half_up_div(rated_w * inertia_milli_s, 1000)


def droop_response_w(rated_w: int, droop_bp: int, nominal_freq_milli_hz: int) -> int:
    """Power change for a 0.5 Hz excursion at the declared droop.

    Droop ``d`` means full power over ``d`` of nominal frequency, so
    a deviation ``df`` moves ``rated * (df / f0) / d`` watts.
    """
    return half_up_div(rated_w * 500 * 10_000, nominal_freq_milli_hz * droop_bp)


def expected_inertia_w(
    rated_w: int, inertia_milli_s: int, nominal_freq_milli_hz: int, rocof_milli_hz_per_s: int
) -> int:
    """Inertial power ``2 * H * S / f0 * RoCoF`` in watts.

    The swing equation in the form an operator can check: at a
    rate of change of frequency of 1 Hz/s a 5 s machine on a 50 Hz
    system answers with a fifth of its rating.
    """
    return half_up_div(
        2 * inertia_milli_s * rated_w * rocof_milli_hz_per_s,
        nominal_freq_milli_hz * 1000,
    )


_UNIT_SELECT = (
    "SELECT gf_units.*, sites.code AS site_code"
    " FROM gf_units JOIN sites ON sites.id = gf_units.site_id"
)
_UNIT_SPEC: Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "control_mode",
    "rated_w",
    kw_field("rated_kw", "rated_w"),
    "operating_w",
    kw_field("operating_kw", "operating_w"),
    "inertia_milli_s",
    milli_field("inertia_s", "inertia_milli_s"),
    "droop_bp",
    bp_field("droop_percent", "droop_bp"),
    "nominal_freq_milli_hz",
    milli_field("nominal_freq_hz", "nominal_freq_milli_hz"),
    "fault_current_milli_pu",
    milli_field("fault_current_pu", "fault_current_milli_pu"),
    "status",
    "created_by",
    *SPEC_TAIL,
)
unit_row = row_lookup(_UNIT_SELECT, "gf_units", "grid-forming unit")


def present_unit(store: Store, row: Row) -> Payload:
    presented = present(row, _UNIT_SPEC)
    rated = int(row["rated_w"])
    headroom = rated - int(row["operating_w"])
    totals = require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM gf_tests WHERE unit_id = ?"
            "   AND status = 'verified') AS verified_tests,"
            " (SELECT COUNT(*) FROM gf_contracts WHERE unit_id = ?"
            "   AND status IN ('draft','active','suspended')) AS live_contracts,"
            " (SELECT COALESCE(SUM(committed_w), 0) FROM gf_contracts"
            "   WHERE unit_id = ? AND status = 'active') AS committed_w,"
            " (SELECT COUNT(*) FROM gf_events WHERE unit_id = ?"
            "   AND status = 'verified') AS verified_events",
            (row["id"],) * 4,
        )
    )
    presented["headroom_w"] = headroom
    presented["headroom_bp"] = ratio_bp(headroom, rated)
    presented["kinetic_energy_ws"] = kinetic_energy_ws(rated, int(row["inertia_milli_s"]))
    presented["droop_response_500mhz_w"] = droop_response_w(
        rated, int(row["droop_bp"]), int(row["nominal_freq_milli_hz"])
    )
    presented["fault_current_w"] = half_up_div(rated * int(row["fault_current_milli_pu"]), 1000)
    presented["verified_tests"] = int(totals["verified_tests"])
    presented["live_contracts"] = int(totals["live_contracts"])
    presented["committed_w"] = int(totals["committed_w"])
    presented["uncommitted_headroom_w"] = headroom - int(totals["committed_w"])
    presented["verified_events"] = int(totals["verified_events"])
    return presented


get_unit = derived_presenter(unit_row, present_unit)
list_units = presenting_lister(
    "list_units",
    _UNIT_SELECT,
    _UNIT_SPEC,
    "gf_units.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "gf_units.status", validate.choice_filter(UNIT_STATUSES, "status")),
        (
            "control_mode",
            "gf_units.control_mode",
            validate.choice_filter(CONTROL_MODES, "control_mode"),
        ),
    ),
    get_unit,
)
