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

from datetime import datetime, timedelta

from solvara import entity, grid, metering, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row, site_capacity
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc, parse_day, parse_instant, require_period
from solvara.units import format_kw, format_kwh, half_up_div, ratio_bp, require_non_negative

_SELECT = (
    "SELECT grid_instructions.*, sites.code AS site_code,"
    " grid_agreements.code AS agreement_code FROM grid_instructions"
    " JOIN sites ON sites.id = grid_instructions.site_id"
    " LEFT JOIN grid_agreements ON grid_agreements.id = grid_instructions.agreement_id"
)
_SPEC: entity.Spec = (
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


instruction_row = entity.row_lookup(_SELECT, "grid_instructions", "grid instruction")


def get_instruction(store: Store, code: str) -> Payload:
    return entity.present(instruction_row(store, code), _SPEC)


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
        entity.require_unique_code(store, "grid_instructions", code, "grid instruction")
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
        return entity.present(instruction_row(store, code), _SPEC)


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
        allowed = {"acknowledged_by", "acknowledged_at", "rejection_reason"}
        if not set(updates) <= allowed:
            raise ValidationError("unknown instruction update column", code="unknown_column")
        assignments = "".join(f", {column} = ?" for column in updates)
        sql = (  # columns checked against the allowlist above
            f"UPDATE grid_instructions SET status = ?{assignments}, updated_at = ? WHERE id = ?"  # noqa: S608
        )
        store.execute(sql, (target, *updates.values(), format_instant(now_utc()), row["id"]))
        store.audit(
            actor, f"grid.instruction_{target}", "grid_instruction", str(row["code"]), detail
        )
        return entity.present(instruction_row(store, code), _SPEC)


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
            grid.add_curtailment(
                store,
                actor,
                code=curtailment_code,
                site_code=str(row["site_code"]),
                starts_at=str(row["starts_at"]),
                ends_at=str(row["ends_at"]),
                limit_w=int(row["limit_w"]),
                reason=f"instruction {row['code']}",
            )
        store.execute(
            "UPDATE grid_instructions SET status = 'complied', complied_by = ?,"
            " complied_at = ?, curtailment_code = ?, updated_at = ? WHERE id = ?",
            (actor, format_instant(moment), curtailment_code, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "grid.instruction_complied", "grid_instruction", str(row["code"]))
        return entity.present(instruction_row(store, code), _SPEC)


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
        if row["complied_by"] == actor:
            raise ConflictError(
                "the person who complied cannot verify their own compliance",
                code="segregation_of_duties",
            )
        if moment < parse_instant(str(row["ends_at"])):
            raise ValidationError(
                "verification measures the whole window; it cannot precede its end",
                code="bad_timestamp",
            )
        store.execute(
            "UPDATE grid_instructions SET status = 'verified', verified_by = ?,"
            " verified_at = ?, measured_peak_w = ?, updated_at = ? WHERE id = ?",
            (actor, format_instant(moment), measured_peak_w, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "grid.instruction_verified", "grid_instruction", str(row["code"]))
        return entity.present(instruction_row(store, code), _SPEC)


def _interval_average_w(energy_wh: int, seconds: int) -> int:
    return half_up_div(energy_wh * 3600, seconds) if seconds > 0 else 0


def compliance_report(store: Store, *, site_code: str, start: datetime, end: datetime) -> Payload:
    """Export intervals replayed against the effective limit.

    The ceiling for an interval is the tighter of the effective
    limits at its start and end, so a limit tightening mid-interval
    is not averaged away. Intervals with no recorded ceiling are
    counted as unassessed rather than compliant.
    """
    require_period(start, end, "compliance window")
    site = get_site_row(store, site_code)
    intervals = metering.intervals_between(
        store, site_code=site_code, kind="export", start=start, end=end
    )
    breaches: list[Payload] = []
    unassessed = 0
    partial = False
    excess_wh = 0
    peak_w = 0
    for interval in intervals:
        partial = partial or bool(interval["partial"])
        if interval["starts_at"] is None:
            unassessed += 1
            continue
        begin = parse_instant(str(interval["starts_at"]))
        finish = parse_instant(str(interval["ends_at"]))
        seconds = int((finish - begin).total_seconds())
        average_w = _interval_average_w(int(interval["energy_wh"]), seconds)
        peak_w = max(peak_w, average_w)
        ceilings = [
            int(
                grid.effective_limit_w(store, site_code, format_instant(moment))[
                    "effective_limit_w"
                ]
            )
            for moment in (begin, finish)
        ]
        recorded = [ceiling for ceiling in ceilings]
        if all(ceiling == 0 for ceiling in recorded) and not _has_full_stop(
            store, site_code, begin, finish
        ):
            unassessed += 1
            continue
        ceiling_w = min(recorded)
        if average_w > ceiling_w:
            excess = half_up_div((average_w - ceiling_w) * seconds, 3600)
            excess_wh += excess
            breaches.append(
                {
                    "meter": interval["meter"],
                    "starts_at": interval["starts_at"],
                    "ends_at": interval["ends_at"],
                    "energy_wh": interval["energy_wh"],
                    "average_w": average_w,
                    "ceiling_w": ceiling_w,
                    "excess_wh": excess,
                    "partial": bool(interval["partial"]),
                }
            )
    assessed = len(intervals) - unassessed
    return {
        "site": site["code"],
        "from": format_instant(start),
        "to": format_instant(end),
        "intervals": len(intervals),
        "assessed_intervals": assessed,
        "unassessed_intervals": unassessed,
        "breaches": breaches,
        "breach_count": len(breaches),
        "excess_wh": excess_wh,
        "excess_kwh": format_kwh(excess_wh),
        "peak_average_w": peak_w,
        "compliance_bp": ratio_bp(assessed - len(breaches), assessed) if assessed else None,
        "partial": partial or unassessed > 0,
    }


def _has_full_stop(store: Store, site_code: str, begin: datetime, finish: datetime) -> bool:
    """True when a 0 W source binds at either end (a real full stop)."""
    for moment in (begin, finish):
        report = grid.effective_limit_w(store, site_code, format_instant(moment))
        if any(int(source["limit_w"]) == 0 for source in report["sources"]):
            return True
    return False


def headroom_report(store: Store, *, site_code: str, at: str) -> Payload:
    """Operating rated power against the effective ceiling at an instant."""
    limit = grid.effective_limit_w(store, site_code, at)
    capacity = site_capacity(store, site_code)
    operating_w = int(capacity["operating_rated_w"])
    ceiling_w = int(limit["effective_limit_w"])
    return {
        "site": site_code,
        "at": limit["at"],
        "operating_rated_w": operating_w,
        "installed_rated_w": capacity["installed_rated_w"],
        "effective_limit_w": ceiling_w,
        "binding_source": limit["binding_source"],
        "agreement": limit["agreement"],
        "headroom_w": ceiling_w - operating_w if ceiling_w else None,
        "utilisation_bp": ratio_bp(operating_w, ceiling_w) if ceiling_w else None,
        "over_limit": bool(ceiling_w) and operating_w > ceiling_w,
        "sources": limit["sources"],
    }


def agreement_outlook(store: Store, *, as_of: str, within_days: int) -> Payload:
    """Agreements expiring inside a horizon, with successor coverage.

    A site whose governing agreement lapses without a successor loses
    its recorded export ceiling, so each expiring agreement reports
    whether another agreement at the same site starts on or before
    the day this one ends. ``uncovered`` counts the ones that do not.
    """
    if within_days < 0:
        raise ValidationError("within_days must not be negative", code="negative_value")
    start = parse_day(as_of, "as_of")
    horizon = start + timedelta(days=within_days)
    rows = store.fetch_all(
        "SELECT grid_agreements.*, sites.code AS site_code FROM grid_agreements"
        " JOIN sites ON sites.id = grid_agreements.site_id"
        " WHERE grid_agreements.status IN ('active', 'suspended')"
        " AND grid_agreements.ends_on > ? AND grid_agreements.ends_on <= ?"
        " ORDER BY grid_agreements.ends_on, grid_agreements.code",
        (start.isoformat(), horizon.isoformat()),
    )
    expiring: list[Payload] = []
    for row in rows:
        successor = store.fetch_one(
            "SELECT code FROM grid_agreements WHERE site_id = ? AND id != ?"
            " AND status IN ('draft', 'active', 'suspended')"
            " AND starts_on <= ? AND ends_on > ? ORDER BY starts_on LIMIT 1",
            (row["site_id"], row["id"], row["ends_on"], row["ends_on"]),
        )
        expiring.append(
            {
                "agreement": row["code"],
                "site": row["site_code"],
                "operator": row["operator"],
                "status": row["status"],
                "ends_on": row["ends_on"],
                "days_remaining": (parse_day(str(row["ends_on"])) - start).days,
                "export_limit_w": int(row["export_limit_w"]),
                "successor": successor["code"] if successor is not None else None,
                "covered": successor is not None,
            }
        )
    uncovered = sum(1 for item in expiring if not item["covered"])
    return {
        "as_of": start.isoformat(),
        "within_days": within_days,
        "horizon": horizon.isoformat(),
        "expiring": expiring,
        "expiring_count": len(expiring),
        "uncovered_count": uncovered,
    }
