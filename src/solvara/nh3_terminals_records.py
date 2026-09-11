"""Ammonia terminals: either end of a shipping corridor.

Split from ``nh3_terminals`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``nh3_terminals``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.render import Payload
from solvara.store import Row, Store

ROLES = ("export", "import")
TRANSFER_MODES = ("marine_arm", "flexible_hose")
TERMINAL_STATUSES = ("draft", "active", "suspended", "retired")
TERMINAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")
# Most berths each transfer mode credibly runs on one jetty.
MAX_BERTHS = {"marine_arm": 4, "flexible_hose": 2}
# Fastest loading rate each mode may promise, tonnes/hour: a
# hose string and its vapour return do not match a hard arm.
MAX_LOADING_RATE_TPH = {"marine_arm": 3_000, "flexible_hose": 1_200}
# Purity floor a terminal must demand per role, bp: export
# cargo is sold on its assay at the far end of the corridor.
MIN_PURITY_FLOOR_BP = {"export": 9_900, "import": 9_800}
# Water ceiling a terminal may allow per role, ppm.
MAX_WATER_CEILING_PPM = {"export": 300, "import": 500}
# Smallest sphere parcel one berth must be able to draw, t.
MIN_PARCEL_TONNES = 5_000

require_range = validate.range_checker("nh3")

_SELECT = (
    "SELECT nh3_terminals.*, sites.code AS site_code"
    " FROM nh3_terminals"
    " JOIN sites ON sites.id = nh3_terminals.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "corridor_ref",
    "terminal_ref",
    "role",
    "transfer_mode",
    "status",
    "commissioned_on",
    "berth_count",
    "storage_capacity_tonnes",
    "max_loading_rate_tph",
    "max_turnaround_hours",
    "min_purity_bp",
    "max_water_ppm",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
terminal_row = entity.row_lookup(
    _SELECT, "nh3_terminals", "ammonia terminal", "nh3_terminal_not_found"
)


def berth_cap(transfer_mode: str) -> int:
    """Most berths the transfer mode credibly runs."""
    return MAX_BERTHS[validate.require_choice(transfer_mode, TRANSFER_MODES, "transfer_mode")]


def loading_rate_cap_tph(transfer_mode: str) -> int:
    """Fastest loading rate the mode may credibly promise."""
    return MAX_LOADING_RATE_TPH[
        validate.require_choice(transfer_mode, TRANSFER_MODES, "transfer_mode")
    ]


def purity_floor_bp(role: str) -> int:
    """Lowest purity floor the corridor role may demand."""
    return MIN_PURITY_FLOOR_BP[validate.require_choice(role, ROLES, "role")]


def terminal_totals(store: Store, terminal_id: object) -> Row:
    """Child-record figures derived from sphere/call/check rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM nh3_spheres"
            "   WHERE terminal_id = ? AND status = 'approved')"
            "   AS approved_spheres,"
            " (SELECT COUNT(*) FROM nh3_spheres"
            "   WHERE terminal_id = ? AND status <> 'quarantined')"
            "   AS spheres,"
            " (SELECT COUNT(*) FROM nh3_calls"
            "   WHERE terminal_id = ? AND status <> 'void')"
            "   AS calls,"
            " (SELECT COUNT(*) FROM nh3_calls"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_calls,"
            " (SELECT COUNT(*) FROM nh3_calls"
            "   WHERE terminal_id = ? AND status = 'recorded')"
            "   AS unverified_calls,"
            " (SELECT COALESCE(SUM(loaded_tonnes), 0)"
            "   FROM nh3_calls"
            "   WHERE terminal_id = ? AND status = 'verified')"
            "   AS verified_loaded_tonnes,"
            " (SELECT COUNT(*) FROM nh3_calls"
            "   WHERE terminal_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_calls,"
            " (SELECT MAX(loaded_on) FROM nh3_calls"
            "   WHERE terminal_id = ? AND status <> 'void')"
            "   AS last_call_on,"
            " (SELECT COUNT(*) FROM nh3_checks"
            "   WHERE terminal_id = ? AND status <> 'void')"
            "   AS checks,"
            " (SELECT COUNT(*) FROM nh3_checks"
            "   WHERE terminal_id = ? AND status = 'recorded')"
            "   AS unverified_checks,"
            " (SELECT COUNT(*) FROM nh3_checks"
            "   WHERE terminal_id = ? AND status <> 'void'"
            "   AND result = 'fail') AS failed_checks",
            (terminal_id,) * 11,
        )
    )


def present_terminal(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = terminal_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "approved_spheres",
            "spheres",
            "calls",
            "verified_calls",
            "unverified_calls",
            "verified_loaded_tonnes",
            "failed_calls",
            "checks",
            "unverified_checks",
            "failed_checks",
        )
    )
    presented["last_call_on"] = totals["last_call_on"]
    presented["unverified_count"] = int(totals["unverified_calls"]) + int(
        totals["unverified_checks"]
    )
    return presented


get_terminal = entity.derived_presenter(terminal_row, present_terminal)
list_terminals = entity.presenting_lister(
    "list_terminals",
    _SELECT,
    _SPEC,
    "nh3_terminals.corridor_ref, nh3_terminals.terminal_ref, nh3_terminals.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("role", "nh3_terminals.role", validate.choice_filter(ROLES, "role")),
        (
            "transfer_mode",
            "nh3_terminals.transfer_mode",
            validate.choice_filter(TRANSFER_MODES, "transfer_mode"),
        ),
        (
            "status",
            "nh3_terminals.status",
            validate.choice_filter(TERMINAL_STATUSES, "status"),
        ),
        ("corridor_ref", "nh3_terminals.corridor_ref", validate.optional_code),
    ),
    get_terminal,
)
