"""Operator instructions and export-limit compliance.

An instruction is the network operator's order to a site: curtail to
a ceiling, change the limit, disconnect, or reconnect. It moves
issued -> acknowledged -> complied -> verified, with rejection and
cancellation as exits. Complying with a limited instruction creates
the curtailment window that enforces the ceiling, and verification
is a second person's measurement of the peak export actually seen,
so the record shows both what was ordered and what happened.

Compliance replays export meter intervals against the effective
limit: average interval power above the ceiling at either interval
end is a breach, quantified as excess energy above the ceiling.
"""

from __future__ import annotations

from datetime import datetime

from solvara import grid, metering
from solvara.entity import Spec, lister, present, require_row, require_unique_code
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row, site_capacity
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_instant, require_period
from solvara.units import format_kw, format_kwh, half_up_div, ratio_bp, require_non_negative
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

_SELECT = (
    "SELECT grid_instructions.*, sites.code AS site_code,"
    " grid_agreements.code AS agreement_code FROM grid_instructions"
    " JOIN sites ON sites.id = grid_instructions.site_id"
    " LEFT JOIN grid_agreements ON grid_agreements.id = grid_instructions.agreement_id"
)
_SPEC: Spec = (
    ("code", "code"),
    ("site", "site_code"),
    ("agreement", "agreement_code"),
    ("kind", "kind"),
    ("status", "status"),
    ("issued_at", "issued_at"),
    ("starts_at", "starts_at"),
    ("ends_at", "ends_at"),
    ("limit_w", "limit_w"),
    (
        "limit_kw",
        lambda r: format_kw(int(r["limit_w"])) if r["limit_w"] is not None else None,
    ),
    ("reason", "reason"),
    ("acknowledged_by", "acknowledged_by"),
    ("acknowledged_at", "acknowledged_at"),
    ("complied_by", "complied_by"),
    ("complied_at", "complied_at"),
    ("curtailment", "curtailment_code"),
    ("verified_by", "verified_by"),
    ("verified_at", "verified_at"),
    ("measured_peak_w", "measured_peak_w"),
    (
        "compliant",
        lambda r: (
            None
            if r["measured_peak_w"] is None or r["limit_w"] is None
            else int(r["measured_peak_w"]) <= int(r["limit_w"])
        ),
    ),
    ("rejection_reason", "rejection_reason"),
)


def instruction_row(store: Store, code: str) -> Row:
    row = store.fetch_one(f"{_SELECT} WHERE grid_instructions.code = ?", (require_code(code),))
    return require_row(row, "grid instruction", code)


def get_instruction(store: Store, code: str) -> Payload:
    return present(instruction_row(store, code), _SPEC)


list_instructions = lister(
    "list_instructions",
    _SELECT,
    _SPEC,
    "grid_instructions.starts_at, grid_instructions.code",
    (
        ("site_code", "sites.code", optional_code),
        ("status", "grid_instructions.status", choice_filter(grid.INSTRUCTION_STATUSES, "status")),
        ("kind", "grid_instructions.kind", choice_filter(grid.INSTRUCTION_KINDS, "kind")),
    ),
)


def issue_instruction(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    issued_at: str,
    starts_at: str,
    ends_at: str,
    limit_w: int | None = None,
    reason: str = "",
) -> Payload:
    """Record an operator order; limited kinds must carry a ceiling."""
    code = require_code(code)
    kind = require_choice(kind, grid.INSTRUCTION_KINDS, "kind")
    issued = parse_instant(issued_at, "issued_at")
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    require_period(start, end, "instruction")
    if issued > start:
        raise ValidationError(
            "an instruction cannot be issued after its window starts",
            code="instruction_issued_late",
        )
    if kind in grid.LIMITED_KINDS and limit_w is None:
        raise ValidationError(f"a {kind} instruction requires a limit", code="limit_required")
    if kind == "disconnect":
        limit_w = 0 if limit_w is None else limit_w
        if limit_w != 0:
            raise ValidationError("a disconnect instruction has a zero limit", code="bad_limit")
    if kind == "reconnect" and limit_w is not None:
        raise ValidationError("a reconnect instruction carries no limit", code="bad_limit")
    if limit_w is not None:
        require_non_negative(limit_w, "limit")
    reason = optional_text(reason, "reason")
    stamp = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        agreement = grid.active_agreement_at(store, int(site["id"]), start.date().isoformat())
        if (
            agreement is not None
            and limit_w is not None
            and limit_w > int(agreement["export_limit_w"])
        ):
            raise ValidationError(
                f"instruction limit {limit_w} W exceeds agreement"
                f" {agreement['code']} ceiling {agreement['export_limit_w']} W",
                code="instruction_above_agreement",
            )
        require_unique_code(store, "grid_instructions", code, "grid instruction")
        store.execute(
            "INSERT INTO grid_instructions(code, site_id, agreement_id, kind, status,"
            " issued_at, starts_at, ends_at, limit_w, reason, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'issued', ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                site["id"],
                agreement["id"] if agreement is not None else None,
                kind,
                format_instant(issued),
                format_instant(start),
                format_instant(end),
                limit_w,
                reason,
                stamp,
                stamp,
            ),
        )
        store.audit(
            actor, "grid.instruction_issue", "grid_instruction", code, f"{kind} at {site_code}"
        )
        return present(instruction_row(store, code), _SPEC)


def _transition(
    store: Store,
    actor: str,
    code: str,
    *,
    from_statuses: tuple[str, ...],
    target: str,
    updates: dict[str, object],
    detail: str = "",
) -> Payload:
    with store.transaction():
        row = instruction_row(store, code)
        current = str(row["status"])
        if current == target:
            raise ConflictError(f"instruction {code} is already {target}", code="already_in_status")
        if current not in from_statuses:
            raise ConflictError(
                f"instruction {code} cannot move from {current} to {target}",
                code="bad_transition",
            )
        assignments = "".join(f", {column} = ?" for column in updates)
        store.execute(
            f"UPDATE grid_instructions SET status = ?{assignments}, updated_at = ?" " WHERE id = ?",
            (target, *updates.values(), format_instant(now_utc()), row["id"]),
        )
        store.audit(
            actor, f"grid.instruction_{target}", "grid_instruction", str(row["code"]), detail
        )
        return present(instruction_row(store, code), _SPEC)


def acknowledge_instruction(store: Store, actor: str, code: str, *, at: str) -> Payload:
    moment = parse_instant(at, "at")
    row = instruction_row(store, code)
    if moment < parse_instant(str(row["issued_at"])):
        raise ValidationError("acknowledgement precedes issuance", code="bad_timestamp")
    return _transition(
        store,
        actor,
        code,
        from_statuses=("issued",),
        target="acknowledged",
        updates={"acknowledged_by": actor, "acknowledged_at": format_instant(moment)},
    )


def reject_instruction(store: Store, actor: str, code: str, *, reason: str) -> Payload:
    reason = optional_text(reason, "reason")
    if not reason:
        raise ValidationError("rejecting an instruction requires a reason", code="note_required")
    return _transition(
        store,
        actor,
        code,
        from_statuses=("issued", "acknowledged"),
        target="rejected",
        updates={"rejection_reason": reason},
        detail=reason,
    )


def cancel_instruction(store: Store, actor: str, code: str) -> Payload:
    return _transition(
        store,
        actor,
        code,
        from_statuses=("issued", "acknowledged"),
        target="cancelled",
        updates={},
    )
