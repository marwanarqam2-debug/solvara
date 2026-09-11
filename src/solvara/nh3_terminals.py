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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

from solvara.nh3_terminals_records import (
    ROLES as ROLES,
    TRANSFER_MODES as TRANSFER_MODES,
    TERMINAL_STATUSES as TERMINAL_STATUSES,
    TERMINAL_TRANSITIONS as TERMINAL_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    MAX_BERTHS as MAX_BERTHS,
    MAX_LOADING_RATE_TPH as MAX_LOADING_RATE_TPH,
    MIN_PURITY_FLOOR_BP as MIN_PURITY_FLOOR_BP,
    MAX_WATER_CEILING_PPM as MAX_WATER_CEILING_PPM,
    MIN_PARCEL_TONNES as MIN_PARCEL_TONNES,
    require_range as require_range,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    terminal_row as terminal_row,
    berth_cap as berth_cap,
    loading_rate_cap_tph as loading_rate_cap_tph,
    purity_floor_bp as purity_floor_bp,
    terminal_totals as terminal_totals,
    present_terminal as present_terminal,
    get_terminal as get_terminal,
    list_terminals as list_terminals,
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
