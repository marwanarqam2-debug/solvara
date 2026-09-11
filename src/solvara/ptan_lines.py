"""Pilot lines: where a perovskite top cell meets its bottom cell.

A line is one pilot coating line in one programme, depositing
perovskite onto one bottom cell -- silicon heterojunction,
silicon TOPCon or CIGS -- by one method: slot-die, blade,
vapour or hybrid. It fixes substrate width and daily
throughput, and the promises output is judged against: the
target tandem efficiency, the coating yield floor, the
thickness-uniformity ceiling and the absorber thickness
window. The envelope is physical, not aspirational: a blade
coater does not hold slot-die width or throughput, a vapour
line does not promise slot-die uniformity, and a heterojunction
tandem that targets no more than a CIGS tandem is not pushing
the stack it claims. One live line reference per programme
per site. Approval and retirement are second-person, and
retirement needs no unverified run or stability check left
open and no approved batch still standing. Child figures are
derived from run, batch and check rows.

Distinct from PV manufacturing (``pvm_*``: conventional
modules at factory scale) and PV recycling (``pvre_*``:
material recovery from retired modules): this is the pilot
proof that a tandem stack coats, performs and lasts.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

from solvara.ptan_lines_records import (
    BOTTOM_CELLS as BOTTOM_CELLS,
    COATING_METHODS as COATING_METHODS,
    LINE_STATUSES as LINE_STATUSES,
    LINE_TRANSITIONS as LINE_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    MAX_WIDTH_MM as MAX_WIDTH_MM,
    MAX_THROUGHPUT as MAX_THROUGHPUT,
    MAX_UNIFORMITY_BP as MAX_UNIFORMITY_BP,
    MIN_YIELD_FLOOR_BP as MIN_YIELD_FLOOR_BP,
    MIN_TARGET_EFFICIENCY_BP as MIN_TARGET_EFFICIENCY_BP,
    MAX_THICKNESS_WINDOW_NM as MAX_THICKNESS_WINDOW_NM,
    require_range as require_range,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    line_row as line_row,
    width_cap_mm as width_cap_mm,
    throughput_cap as throughput_cap,
    uniformity_cap_bp as uniformity_cap_bp,
    yield_floor_bp as yield_floor_bp,
    target_floor_bp as target_floor_bp,
    line_totals as line_totals,
    present_line as present_line,
    get_line as get_line,
)

list_lines = entity.presenting_lister(
    "list_lines",
    _SELECT,
    _SPEC,
    "ptan_lines.programme_ref, ptan_lines.line_ref, ptan_lines.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "bottom_cell",
            "ptan_lines.bottom_cell",
            validate.choice_filter(BOTTOM_CELLS, "bottom_cell"),
        ),
        (
            "coating_method",
            "ptan_lines.coating_method",
            validate.choice_filter(COATING_METHODS, "coating_method"),
        ),
        ("status", "ptan_lines.status", validate.choice_filter(LINE_STATUSES, "status")),
        ("programme_ref", "ptan_lines.programme_ref", validate.optional_code),
    ),
    get_line,
)


def require_open_line(store: Store, code: str) -> Row:
    """Line row for child records; retired lines take none."""
    row = line_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"pilot line {code} is {row['status']}",
            code="ptan_line_retired",
        )
    return row


def require_active_line(store: Store, code: str) -> Row:
    """Line row for a coating run; only active lines coat."""
    row = require_open_line(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"pilot line {code} is {row['status']};" " a coating run needs an active line",
            code="ptan_line_not_active",
        )
    return row


def add_line(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    programme_ref: str,
    line_ref: str,
    bottom_cell: str,
    coating_method: str,
    commissioned_on: str,
    substrate_width_mm: int,
    throughput_wafers_day: int,
    target_efficiency_bp: int,
    min_yield_bp: int,
    max_uniformity_bp: int,
    min_thickness_nm: int,
    max_thickness_nm: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    bottom_cell = validate.require_choice(bottom_cell, BOTTOM_CELLS, "bottom_cell")
    coating_method = validate.require_choice(coating_method, COATING_METHODS, "coating_method")
    programme_ref = validate.require_code(programme_ref, "programme_ref")
    line_ref = validate.require_code(line_ref, "line_ref")
    commissioned = parse_day(commissioned_on, "commissioned_on").isoformat()
    require_range("substrate_width_mm", substrate_width_mm, 50, 2_000)
    require_range("throughput_wafers_day", throughput_wafers_day, 1, 10_000)
    require_range("target_efficiency_bp", target_efficiency_bp, 1_500, 4_000)
    require_range("min_yield_bp", min_yield_bp, 5_000, 10_000)
    require_range("max_uniformity_bp", max_uniformity_bp, 10, 2_000)
    require_range("min_thickness_nm", min_thickness_nm, 100, 2_000)
    require_range("max_thickness_nm", max_thickness_nm, 100, 3_000)
    if substrate_width_mm > MAX_WIDTH_MM[coating_method]:
        raise errors.ValidationError(
            f"substrate_width_mm {substrate_width_mm} exceeds the"
            f" {coating_method} cap {MAX_WIDTH_MM[coating_method]}",
            code="ptan_width_above_method",
        )
    if throughput_wafers_day > MAX_THROUGHPUT[coating_method]:
        raise errors.ValidationError(
            f"throughput_wafers_day {throughput_wafers_day} exceeds"
            f" the {coating_method} cap {MAX_THROUGHPUT[coating_method]}",
            code="ptan_throughput_above_method",
        )
    if max_uniformity_bp > MAX_UNIFORMITY_BP[coating_method]:
        raise errors.ValidationError(
            f"max_uniformity_bp {max_uniformity_bp} is looser than"
            f" the {coating_method} ceiling {MAX_UNIFORMITY_BP[coating_method]}",
            code="ptan_uniformity_above_method",
        )
    if min_yield_bp < MIN_YIELD_FLOOR_BP[coating_method]:
        raise errors.ValidationError(
            f"min_yield_bp {min_yield_bp} is below the"
            f" {coating_method} floor {MIN_YIELD_FLOOR_BP[coating_method]}",
            code="ptan_yield_floor_too_low",
        )
    if target_efficiency_bp < MIN_TARGET_EFFICIENCY_BP[bottom_cell]:
        raise errors.ValidationError(
            f"target_efficiency_bp {target_efficiency_bp} is below"
            f" the {bottom_cell} floor {MIN_TARGET_EFFICIENCY_BP[bottom_cell]}",
            code="ptan_target_below_bottom_cell",
        )
    if max_thickness_nm <= min_thickness_nm:
        raise errors.ValidationError(
            f"max_thickness_nm {max_thickness_nm} does not exceed"
            f" min_thickness_nm {min_thickness_nm}",
            code="ptan_thickness_window_empty",
        )
    if max_thickness_nm - min_thickness_nm > MAX_THICKNESS_WINDOW_NM:
        raise errors.ValidationError(
            f"thickness window {max_thickness_nm - min_thickness_nm} nm"
            f" exceeds {MAX_THICKNESS_WINDOW_NM} nm; it would judge nothing",
            code="ptan_thickness_window_too_wide",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM ptan_lines WHERE site_id = ?"
            " AND programme_ref = ? AND line_ref = ?"
            " AND status <> 'retired'",
            (site["id"], programme_ref, line_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live line"
                f" {clash['code']} for {programme_ref}/{line_ref}",
                code="ptan_line_duplicate_ref",
            )
        return entity.create_row(
            store,
            actor,
            table="ptan_lines",
            label="pilot line",
            values={
                "code": code,
                "site_id": site["id"],
                "programme_ref": programme_ref,
                "line_ref": line_ref,
                "bottom_cell": bottom_cell,
                "coating_method": coating_method,
                "status": "draft",
                "commissioned_on": commissioned,
                "substrate_width_mm": substrate_width_mm,
                "throughput_wafers_day": throughput_wafers_day,
                "target_efficiency_bp": target_efficiency_bp,
                "min_yield_bp": min_yield_bp,
                "max_uniformity_bp": max_uniformity_bp,
                "min_thickness_nm": min_thickness_nm,
                "max_thickness_nm": max_thickness_nm,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="ptanline.add",
            entity="ptan_line",
            detail=f"{site_code} {bottom_cell} {programme_ref}/{line_ref}",
            present_row=lambda s, c: get_line(s, c),
        )


def set_line_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LINE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = line_row(store, code)
        entity.check_transition("pilot line", code, str(row["status"]), target, LINE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="ptan_line_activated_before_commissioned",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row, "created_by", actor, "pilot line", code, "registered", "approve it"
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row, "created_by", actor, "pilot line", code, "registered", "retire it"
            )
            if day < str(row["commissioned_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes commissioned_on {row['commissioned_on']}",
                    code="ptan_line_retired_before_commissioned",
                )
            entity.require_no_blockers(
                store,
                row,
                "pilot line",
                (
                    (
                        "SELECT code FROM ptan_batches"
                        " WHERE line_id = ? AND status = 'approved'"
                        " ORDER BY code LIMIT 1",
                        "approved tandem batch",
                        "ptan_line_batches_approved",
                    ),
                    (
                        "SELECT code FROM ptan_coating_runs"
                        " WHERE line_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified coating run",
                        "ptan_line_runs_unverified",
                    ),
                    (
                        "SELECT code FROM ptan_stability_checks"
                        " WHERE line_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified stability check",
                        "ptan_line_checks_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ptan_lines",
            label="pilot line",
            row=row,
            target=target,
            transitions=LINE_TRANSITIONS,
            audit_action="ptanline.status",
            entity="ptan_line",
            extra=extra,
        )
        return get_line(store, code)


def active_share_bp(lines: list[Payload]) -> int | None:
    """Share of listed pilot lines currently active, in bp."""
    active = sum(1 for row in lines if row["status"] == "active")
    return ratio_bp(active, len(lines))
