"""Noise readings: measured versus modelled, and exceedances.

Split from ``noise_readings`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``noise_readings``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, noise, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_tenths

READING_STATUSES = ("recorded", "validated", "invalidated")
EXCEEDANCE_STATUSES = ("compliant", "open", "acknowledged", "mitigated", "closed", "waived")
EXCEEDANCE_ACTIONS = ("acknowledge", "mitigate", "close", "waive")

READING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("validated", "invalidated"),
    "validated": ("invalidated",),
    "invalidated": (),
}
# action -> (allowed from, target)
_EXCEEDANCE_MOVES: dict[str, tuple[tuple[str, ...], str]] = {
    "acknowledge": (("open",), "acknowledged"),
    "mitigate": (("acknowledged",), "mitigated"),
    "close": (("mitigated",), "closed"),
    "waive": (("open", "acknowledged"), "waived"),
}

_SELECT = (
    "SELECT noise_readings.*, noise_receptors.code AS receptor_code,"
    " sites.code AS site_code, noise_limits.code AS limit_code"
    " FROM noise_readings"
    " JOIN noise_receptors ON noise_receptors.id = noise_readings.receptor_id"
    " JOIN sites ON sites.id = noise_receptors.site_id"
    " JOIN noise_limits ON noise_limits.id = noise_readings.limit_id"
)
_SPEC: entity.Spec = (
    "code",
    ("receptor", "receptor_code"),
    ("site", "site_code"),
    ("limit", "limit_code"),
    "measured_at",
    "period",
    "measured_tenths",
    entity.tenths_field("measured_dba", "measured_tenths", optional=True),
    "modelled_tenths",
    entity.tenths_field("modelled_dba", "modelled_tenths", optional=True),
    "limit_tenths",
    entity.tenths_field("limit_dba", "limit_tenths"),
    "penalty_tenths",
    entity.tenths_field("penalty_dba", "penalty_tenths"),
    "wind_speed_milli",
    entity.milli_field("wind_speed_ms", "wind_speed_milli", optional=True),
    "wind_bearing_tenths",
    entity.tenths_field("wind_bearing_deg", "wind_bearing_tenths", optional=True),
    "status",
    "exceedance_status",
    "created_by",
    "validated_by",
    "validated_on",
    "exceedance_by",
    "exceedance_on",
    *entity.SPEC_TAIL,
)
reading_row = entity.row_lookup(_SELECT, "noise_readings", "noise reading")


def assessed_tenths(row: Row) -> int:
    """Assessed level: measured beats modelled, plus tonal penalty."""
    base = row["measured_tenths"] if row["measured_tenths"] is not None else row["modelled_tenths"]
    return int(base) + int(row["penalty_tenths"])


def margin_tenths(row: Row) -> int:
    """Assessed minus limit; positive is an exceedance, in tenths."""
    return assessed_tenths(row) - int(row["limit_tenths"])


def present_reading(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    assessed = assessed_tenths(row)
    margin = margin_tenths(row)
    presented["assessed_tenths"] = assessed
    presented["assessed_dba"] = format_tenths(assessed)
    presented["margin_tenths"] = margin
    presented["margin_dba"] = format_tenths(margin)
    presented["is_exceedance"] = margin > 0
    presented["basis"] = "measured" if row["measured_tenths"] is not None else "modelled"
    if row["measured_tenths"] is not None and row["modelled_tenths"] is not None:
        bias = int(row["measured_tenths"]) - int(row["modelled_tenths"])
        presented["model_bias_tenths"] = bias
        presented["model_bias_dba"] = format_tenths(bias)
    else:
        presented["model_bias_tenths"] = None
        presented["model_bias_dba"] = None
    return presented


get_reading = entity.derived_presenter(reading_row, present_reading)

list_readings = entity.presenting_lister(
    "list_readings",
    _SELECT,
    _SPEC,
    "noise_readings.measured_at, noise_readings.code",
    (
        ("receptor_code", "noise_receptors.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "noise_readings.status", validate.choice_filter(READING_STATUSES, "status")),
        ("period", "noise_readings.period", validate.choice_filter(noise.PERIODS, "period")),
        (
            "exceedance_status",
            "noise_readings.exceedance_status",
            validate.choice_filter(EXCEEDANCE_STATUSES, "exceedance_status"),
        ),
    ),
    get_reading,
)
