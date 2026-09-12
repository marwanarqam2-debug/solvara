"""Formation channels: the cycler envelope new cells are formed in.

Split from ``giga_channels`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``giga_channels``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

CHEMISTRIES = ("lfp", "nmc", "nca", "lto")
CHANNEL_STATUSES = ("draft", "active", "suspended", "retired")
CHANNEL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Highest formation voltage each chemistry tolerates, milli-volts.
MAX_VOLTAGE_MILLI_V = {"lfp": 4_000, "nmc": 4_500, "nca": 4_500, "lto": 3_200}
# Formation above 3C damages the SEI it is meant to grow.
MAX_C_RATE_BP = 30_000

_SELECT = (
    "SELECT giga_channels.*, sites.code AS site_code"
    " FROM giga_channels"
    " JOIN sites ON sites.id = giga_channels.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "line_ref",
    "channel_ref",
    "chemistry",
    "status",
    "commissioned_on",
    "slot_count",
    "nominal_capacity_milli_ah",
    entity.milli_field("nominal_capacity_ah", "nominal_capacity_milli_ah"),
    "max_current_milli_a",
    entity.milli_field("max_current_a", "max_current_milli_a"),
    "max_voltage_milli_v",
    entity.milli_field("max_voltage_v", "max_voltage_milli_v"),
    "min_temp_milli_c",
    "max_temp_milli_c",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
channel_row = entity.row_lookup(
    _SELECT, "giga_channels", "formation channel", "giga_channel_not_found"
)


require_range = validate.range_checker("giga")


def c_rate_bp(max_current_milli_a: int, nominal_capacity_milli_ah: int) -> int | None:
    """Current ceiling as a C-rate in basis points of nominal capacity.

    One C is the current that charges the nominal capacity in one
    hour, so milli-amps over milli-amp-hours is the rate directly.
    """
    return ratio_bp(max_current_milli_a, nominal_capacity_milli_ah)


def voltage_ceiling_milli_v(chemistry: str) -> int:
    """Highest formation voltage the chemistry tolerates."""
    return MAX_VOLTAGE_MILLI_V[validate.require_choice(chemistry, CHEMISTRIES, "chemistry")]


def channel_totals(store: Store, channel_id: object) -> Row:
    """Child-record figures derived from grade and safety rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE channel_id = ? AND status <> 'void') AS batches,"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE channel_id = ? AND status = 'verified')"
            "   AS verified_batches,"
            " (SELECT COUNT(*) FROM giga_grades"
            "   WHERE channel_id = ? AND status = 'recorded')"
            "   AS unverified_batches,"
            " (SELECT COALESCE(SUM(cells_count), 0) FROM giga_grades"
            "   WHERE channel_id = ? AND status = 'verified')"
            "   AS verified_cells,"
            " (SELECT COALESCE(SUM(cells_count), 0) FROM giga_grades"
            "   WHERE channel_id = ? AND status = 'verified'"
            "   AND grade IN ('A', 'B')) AS prime_cells,"
            " (SELECT COALESCE(SUM(cells_count), 0) FROM giga_grades"
            "   WHERE channel_id = ? AND status = 'verified'"
            "   AND grade = 'reject') AS reject_cells,"
            " (SELECT COUNT(*) FROM giga_safety_checks"
            "   WHERE channel_id = ? AND status <> 'void')"
            "   AS safety_checks,"
            " (SELECT COUNT(*) FROM giga_safety_checks"
            "   WHERE channel_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks,"
            " (SELECT COUNT(*) FROM giga_safety_checks"
            "   WHERE channel_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT MAX(checked_on) FROM giga_safety_checks"
            "   WHERE channel_id = ? AND status <> 'void')"
            "   AS last_checked_on",
            (channel_id,) * 10,
        )
    )


def present_channel(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = channel_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "batches",
            "verified_batches",
            "unverified_batches",
            "verified_cells",
            "prime_cells",
            "reject_cells",
            "safety_checks",
            "failed_checks",
            "unverified_checks",
        )
    )
    presented["last_checked_on"] = totals["last_checked_on"]
    presented["c_rate_bp"] = c_rate_bp(
        int(row["max_current_milli_a"]),
        int(row["nominal_capacity_milli_ah"]),
    )
    presented["temp_window_milli_c"] = int(row["max_temp_milli_c"]) - int(row["min_temp_milli_c"])
    presented["prime_yield_bp"] = ratio_bp(
        int(totals["prime_cells"]), int(totals["verified_cells"])
    )
    presented["reject_bp"] = ratio_bp(int(totals["reject_cells"]), int(totals["verified_cells"]))
    return presented


get_channel = entity.derived_presenter(channel_row, present_channel)
