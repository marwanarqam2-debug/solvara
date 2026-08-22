"""Ammonia terminals: either end of a shipping corridor.

A terminal is one green-ammonia cargo terminal on one
shipping corridor, either loading carriers for export or
discharging them on import, through a marine loading arm or
a flexible hose. It fixes berth count, pressurised-sphere
storage capacity, and the promises a loading call must meet
there: the loading-rate ceiling the jetty and vapour-return
line can sustain, the berth turnaround ceiling, the purity
floor and the water ceiling of the cargo handed over. The
envelope is physical, not aspirational: a hose berth does
not load at a marine arm's rate or berth as many carriers,
an export terminal may not promise import-grade purity, and
storage must hold at least one full sphere parcel per berth
so a carrier never waits on synthesis. One live terminal
reference per corridor per site. Approval and retirement are
second-person, and retirement needs no unverified call or
check left open and no approved sphere still holding cargo.
Child figures are derived from sphere, call and check rows.

Distinct from e-fuels production (``ef_*``: synthesising the
ammonia), green-corridor bunkering (``gcb_*``: fuelling the
ship itself) and the hydrogen terminal (``hxt_*``: liquid
hydrogen): this is the ammonia cargo crossing, judged on
saleable tonnes loaded inside the terminal's promises.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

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


def require_open_terminal(store: Store, code: str) -> Row:
    """Terminal row for child records; retired takes none."""
    row = terminal_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"ammonia terminal {code} is {row['status']}",
            code="nh3_terminal_retired",
        )
    return row


def require_active_terminal(store: Store, code: str) -> Row:
    """Terminal row for a call; only active terminals load."""
    row = require_open_terminal(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"ammonia terminal {code} is {row['status']};"
            " a loading call needs an active terminal",
            code="nh3_terminal_not_active",
        )
    return row


def add_terminal(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    corridor_ref: str,
    terminal_ref: str,
    role: str,
    transfer_mode: str,
    commissioned_on: str,
    berth_count: int,
    storage_capacity_tonnes: int,
    max_loading_rate_tph: int,
    max_turnaround_hours: int,
    min_purity_bp: int,
    max_water_ppm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    role = validate.require_choice(role, ROLES, "role")
    transfer_mode = validate.require_choice(transfer_mode, TRANSFER_MODES, "transfer_mode")
    corridor_ref = validate.require_code(corridor_ref, "corridor_ref")
    terminal_ref = validate.require_code(terminal_ref, "terminal_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("berth_count", berth_count, 1, 8)
    require_range("storage_capacity_tonnes", storage_capacity_tonnes, 1_000, 200_000)
    require_range("max_loading_rate_tph", max_loading_rate_tph, 100, 5_000)
    require_range("max_turnaround_hours", max_turnaround_hours, 4, 120)
    require_range("min_purity_bp", min_purity_bp, 9_000, 10_000)
    require_range("max_water_ppm", max_water_ppm, 0, 1_000)
    if berth_count > MAX_BERTHS[transfer_mode]:
        raise errors.ValidationError(
            f"berth_count {berth_count} exceeds the {transfer_mode} cap"
            f" {MAX_BERTHS[transfer_mode]}",
            code="nh3_berths_above_mode",
        )
    if max_loading_rate_tph > MAX_LOADING_RATE_TPH[transfer_mode]:
        raise errors.ValidationError(
            f"max_loading_rate_tph {max_loading_rate_tph} exceeds the"
            f" {transfer_mode} cap {MAX_LOADING_RATE_TPH[transfer_mode]}",
            code="nh3_rate_above_mode",
        )
    if storage_capacity_tonnes < berth_count * MIN_PARCEL_TONNES:
        raise errors.ValidationError(
            f"storage_capacity_tonnes {storage_capacity_tonnes} holds"
            f" less than one {MIN_PARCEL_TONNES} t parcel per berth",
            code="nh3_storage_below_berths",
        )
    floor = MIN_PURITY_FLOOR_BP[role]
    if min_purity_bp < floor:
        raise errors.ValidationError(
            f"min_purity_bp {min_purity_bp} is below the {role} floor {floor}",
            code="nh3_purity_floor_too_low",
        )
    ceiling = MAX_WATER_CEILING_PPM[role]
    if max_water_ppm > ceiling:
        raise errors.ValidationError(
            f"max_water_ppm {max_water_ppm} exceeds the {role} ceiling {ceiling}",
            code="nh3_water_ceiling_too_high",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM nh3_terminals WHERE site_id = ?"
            " AND corridor_ref = ? AND terminal_ref = ?"
            " AND status <> 'retired'",
            (site["id"], corridor_ref, terminal_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live terminal"
                f" {clash['code']} for {corridor_ref}/{terminal_ref}",
                code="nh3_terminal_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="nh3_terminals",
            label="ammonia terminal",
            values={
                "code": code,
                "site_id": site["id"],
                "corridor_ref": corridor_ref,
                "terminal_ref": terminal_ref,
                "role": role,
                "transfer_mode": transfer_mode,
                "status": "draft",
                "commissioned_on": commissioned,
                "berth_count": berth_count,
                "storage_capacity_tonnes": storage_capacity_tonnes,
                "max_loading_rate_tph": max_loading_rate_tph,
                "max_turnaround_hours": max_turnaround_hours,
                "min_purity_bp": min_purity_bp,
                "max_water_ppm": max_water_ppm,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="nh3terminal.add",
            entity="nh3_terminal",
            detail=f"{site_code} {role} {corridor_ref}/{terminal_ref}",
            present_row=lambda s, c: get_terminal(s, c),
        )


def set_terminal_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, TERMINAL_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = terminal_row(store, code)
        entity.check_transition(
            "ammonia terminal", code, str(row["status"]), target, TERMINAL_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="nh3_terminal_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row, "created_by", actor, "ammonia terminal", code, "registered", "approve it"
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "ammonia terminal", code, "registered", "retire it"
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="nh3_terminal_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "ammonia terminal",
                (
                    (
                        "SELECT code FROM nh3_spheres"
                        " WHERE terminal_id = ? AND status = 'approved'"
                        " ORDER BY code LIMIT 1",
                        "approved storage sphere",
                        "nh3_terminal_spheres_approved",
                    ),
                    (
                        "SELECT code FROM nh3_calls"
                        " WHERE terminal_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified loading call",
                        "nh3_terminal_calls_unverified",
                    ),
                    (
                        "SELECT code FROM nh3_checks"
                        " WHERE terminal_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified safety check",
                        "nh3_terminal_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="nh3_terminals",
            label="ammonia terminal",
            row=row,
            target=target,
            transitions=TERMINAL_TRANSITIONS,
            audit_action="nh3terminal.status",
            entity="nh3_terminal",
            extra=extra,
        )
        return get_terminal(store, code)


def active_share_bp(terminals: list[Payload]) -> int | None:
    """Share of listed terminals currently active, in bp."""
    active = sum(1 for row in terminals if row["status"] == "active")
    return ratio_bp(active, len(terminals))
