"""Operator instructions and export-limit compliance.

An instruction is the network operator's order to a site: curtail to
a ceiling, change the limit, disconnect, or reconnect. It moves
issued -> acknowledged -> complied -> verified, with rejection and
cancellation as exits. Complying with a limited instruction creates
the curtailment window that enforces the ceiling, and verification
is a second person's measurement of the peak export actually seen,
so the record shows both what was ordered and what happened.

Compliance, headroom and agreement-outlook reporting live in
``grid_reports`` and are re-exported here.
"""

from __future__ import annotations

from solvara import entity, grid, grid_limits, validate
from solvara.entity_lifecycle import (
    require_second_person,
    transitioned,
    update_row,
)
from solvara.entity_present import (
    Spec,
    kw_field,
    present,
    presenter,
)
from solvara.errors import ConflictError, ValidationError
from solvara.grid_reports import agreement_outlook as agreement_outlook
from solvara.grid_reports import compliance_report as compliance_report
from solvara.grid_reports import headroom_report as headroom_report
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import format_instant, parse_instant, require_period
from solvara.units import require_non_negative

_SELECT = (
    "SELECT grid_instructions.*, sites.code AS site_code,"
    " grid_agreements.code AS agreement_code FROM grid_instructions"
    " JOIN sites ON sites.id = grid_instructions.site_id"
    " LEFT JOIN grid_agreements ON grid_agreements.id = grid_instructions.agreement_id"
)
_SPEC: Spec = (
    "code",
    ("site", "site_code"),
    ("agreement", "agreement_code"),
    "kind",
    "status",
    "issued_at",
    "starts_at",
    "ends_at",
    "limit_w",
    kw_field("limit_kw", "limit_w", optional=True),
    "reason",
    "acknowledged_by",
    "acknowledged_at",
    "complied_by",
    "complied_at",
    ("curtailment", "curtailment_code"),
    "verified_by",
    "verified_at",
    "measured_peak_w",
    (
        "compliant",
        lambda r: (
            None
            if r["measured_peak_w"] is None or r["limit_w"] is None
            else int(r["measured_peak_w"]) <= int(r["limit_w"])
        ),
    ),
    "rejection_reason",
)


instruction_row = entity.row_lookup(_SELECT, "grid_instructions", "grid instruction")


get_instruction = presenter(instruction_row, _SPEC)


list_instructions = entity.lister(
    "list_instructions",
    _SELECT,
    _SPEC,
    "grid_instructions.starts_at, grid_instructions.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "grid_instructions.status",
            validate.choice_filter(grid.INSTRUCTION_STATUSES, "status"),
        ),
        ("kind", "grid_instructions.kind", validate.choice_filter(grid.INSTRUCTION_KINDS, "kind")),
    ),
)


def issue_instruction(
    store: Store,
    actor: str,
    *,
    code: str,
    kind: str,
    site_code: str,
    issued_at: str,
    starts_at: str,
    ends_at: str,
    limit_w: int | None = None,
    reason: str = "",
) -> Payload:
    """Record an operator order; limited kinds must carry a ceiling."""
    code = validate.require_code(code)
    kind = validate.require_choice(kind, grid.INSTRUCTION_KINDS, "kind")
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
    reason = validate.optional_text(reason, "reason")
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
        return entity.create_row(
            store,
            actor,
            table="grid_instructions",
            label="grid instruction",
            values={
                "code": code,
                "site_id": site["id"],
                "agreement_id": agreement["id"] if agreement is not None else None,
                "kind": kind,
                "status": "issued",
                "issued_at": format_instant(issued),
                "starts_at": format_instant(start),
                "ends_at": format_instant(end),
                "limit_w": limit_w,
                "reason": reason,
            },
            audit_action="grid.instruction_issue",
            entity="grid_instruction",
            detail=f"{kind} at {site_code}",
            lookup=instruction_row,
            spec=_SPEC,
        )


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
    """One instruction move via the shared transition machinery."""
    return transitioned(
        store,
        actor,
        lookup=instruction_row,
        code=code,
        spec=_SPEC,
        table="grid_instructions",
        label="instruction",
        allowed_from=from_statuses,
        target=target,
        entity="grid_instruction",
        audit_action=f"grid.instruction_{target}",
        audit_detail=detail,
        extra=updates,
    )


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
    reason = validate.optional_text(reason, "reason")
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


def comply_instruction(store: Store, actor: str, code: str, *, at: str) -> Payload:
    """Mark compliance and create the curtailment window that enforces it.

    The curtailment code is derived from the instruction code, so the
    enforcement window is traceable back to the order that caused it.
    Reconnect instructions create no window; they end a disconnect.
    """
    moment = parse_instant(at, "at")
    with store.transaction():
        row = instruction_row(store, code)
        if str(row["status"]) != "acknowledged":
            raise ConflictError(
                f"instruction {code} is {row['status']}; acknowledge it before complying",
                code="bad_transition",
            )
        if moment < parse_instant(str(row["acknowledged_at"])):
            raise ValidationError("compliance precedes acknowledgement", code="bad_timestamp")
        curtailment_code: str | None = None
        if row["limit_w"] is not None:
            curtailment_code = f"{row['code']}-C"
            if len(curtailment_code) > 32:
                raise ValidationError(
                    f"derived curtailment code {curtailment_code} exceeds 32 characters",
                    code="bad_code",
                )
            grid_limits.add_curtailment(
                store,
                actor,
                code=curtailment_code,
                site_code=str(row["site_code"]),
                starts_at=str(row["starts_at"]),
                ends_at=str(row["ends_at"]),
                limit_w=int(row["limit_w"]),
                reason=f"instruction {row['code']}",
            )
        update_row(
            store,
            "grid_instructions",
            row["id"],
            {
                "status": "complied",
                "complied_by": actor,
                "complied_at": format_instant(moment),
                "curtailment_code": curtailment_code,
            },
        )
        store.audit(actor, "grid.instruction_complied", "grid_instruction", str(row["code"]))
        return present(instruction_row(store, code), _SPEC)


def verify_instruction(
    store: Store, actor: str, code: str, *, at: str, measured_peak_w: int
) -> Payload:
    """Second-person verification with the measured peak export.

    The verifier cannot be the person who complied, and the measured
    peak is stored beside the ordered ceiling so compliance is a
    recorded fact, not an assertion.
    """
    moment = parse_instant(at, "at")
    require_non_negative(measured_peak_w, "measured_peak")
    with store.transaction():
        row = instruction_row(store, code)
        if str(row["status"]) != "complied":
            raise ConflictError(
                f"instruction {code} is {row['status']}; only complied"
                " instructions can be verified",
                code="bad_transition",
            )
        require_second_person(
            row["complied_by"], actor, "the person who complied cannot verify their own compliance"
        )
        if moment < parse_instant(str(row["ends_at"])):
            raise ValidationError(
                "verification measures the whole window; it cannot precede its end",
                code="bad_timestamp",
            )
        update_row(
            store,
            "grid_instructions",
            row["id"],
            {
                "status": "verified",
                "verified_by": actor,
                "verified_at": format_instant(moment),
                "measured_peak_w": measured_peak_w,
            },
        )
        store.audit(actor, "grid.instruction_verified", "grid_instruction", str(row["code"]))
        return present(instruction_row(store, code), _SPEC)
