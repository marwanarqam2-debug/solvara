"""Report packs: frozen portfolio KPI snapshots for a period.

A pack starts as a draft naming a half-open date period. Generating
it computes the portfolio KPIs live (see ``pack_metrics``) and
freezes them into ``pack_lines``; regenerating a generated pack
replaces the snapshot, but an approved pack is immutable. Approval
is a second person's decision: neither the creator nor the generator
may approve. Comparing two packs reports the exact delta per metric
and flags worsening movement in the negative-direction metrics
(open items, overdue rent, incidents, competency gaps).
"""

from __future__ import annotations

from solvara import entity, pack_metrics, portfolio, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_bounds, format_instant, now_utc, parse_day

PACK_STATUSES = ("draft", "generated", "approved")
_WORSENING = frozenset(
    {
        "open_work_orders",
        "open_faults",
        "open_alarms",
        "orphan_assets",
        "overdue_rent_cents",
        "overdue_rent_count",
        "incidents_in_period",
        "critical_incidents_in_period",
        "open_incidents",
        "competency_gaps",
        "training_expired_passes",
        "partial_metering",
    }
)

_SPEC: entity.Spec = (
    "code",
    "title",
    "period_start",
    "period_end",
    (
        "period_days",
        lambda r: (parse_day(str(r["period_end"])) - parse_day(str(r["period_start"]))).days,
    ),
    "status",
    "created_by",
    "generated_by",
    "generated_at",
    "approved_by",
    "approved_at",
    "note",
)
pack_row = entity.row_lookup("SELECT * FROM report_packs", "report_packs", "report pack")


def _lines(store: Store, pack_id: int) -> list[Payload]:
    rows = store.fetch_all(
        "SELECT section, metric, value_int, unit FROM pack_lines"
        " WHERE pack_id = ? ORDER BY section, metric",
        (pack_id,),
    )
    return [
        {
            "section": row["section"],
            "metric": row["metric"],
            "value": int(row["value_int"]),
            "unit": row["unit"],
        }
        for row in rows
    ]


def _present(store: Store, row: Row, *, with_lines: bool) -> Payload:
    payload = entity.present(row, _SPEC)
    lines = _lines(store, int(row["id"]))
    payload["line_count"] = len(lines)
    payload["sections"] = sorted({str(line["section"]) for line in lines})
    if with_lines:
        payload["lines"] = lines
    return payload


def add_pack(
    store: Store,
    actor: str,
    *,
    code: str,
    title: str,
    period_start: str,
    period_end: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    title = validate.require_name(title, "title")
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    if end <= start:
        raise ValidationError("pack period end must be after start", code="bad_period")
    note = validate.optional_text(note, "note")
    with store.transaction():
        entity.require_unique_code(store, "report_packs", code, "report pack")
        entity.insert_coded_row(
            store,
            actor,
            table="report_packs",
            values={
                "code": code,
                "title": title,
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="pack.add",
            entity="report_pack",
            detail=f"{start.isoformat()}..{end.isoformat()}",
        )
        return _present(store, pack_row(store, code), with_lines=False)


def get_pack(store: Store, code: str) -> Payload:
    """One pack with its frozen lines (none while still a draft)."""
    return _present(store, pack_row(store, code), with_lines=True)


def list_packs(store: Store, *, status: str | None = None) -> list[Payload]:
    status = (
        validate.require_choice(status, PACK_STATUSES, "status") if status is not None else None
    )
    rows = store.fetch_all(
        "SELECT * FROM report_packs WHERE (? IS NULL OR status = ?)" " ORDER BY period_start, code",
        (status, status),
    )
    return [_present(store, row, with_lines=False) for row in rows]


def generate_pack(store: Store, actor: str, code: str) -> Payload:
    """Freeze live KPIs into the pack, replacing any prior snapshot."""
    with store.transaction():
        row = pack_row(store, code)
        if row["status"] == "approved":
            raise ConflictError(
                f"pack {code} is approved and its snapshot is immutable",
                code="pack_approved",
            )
        lines = pack_metrics.compute_lines(
            store,
            start=parse_day(str(row["period_start"])),
            end=parse_day(str(row["period_end"])),
        )
        store.execute("DELETE FROM pack_lines WHERE pack_id = ?", (row["id"],))
        for section, metric, value, unit in lines:
            store.execute(
                "INSERT INTO pack_lines(pack_id, section, metric, value_int, unit)"
                " VALUES (?, ?, ?, ?, ?)",
                (row["id"], section, metric, value, unit),
            )
        stamp = format_instant(now_utc())
        store.execute(
            "UPDATE report_packs SET status = 'generated', generated_by = ?,"
            " generated_at = ?, updated_at = ? WHERE id = ?",
            (actor, stamp, stamp, row["id"]),
        )
        store.audit(actor, "pack.generate", "report_pack", code, f"{len(lines)} lines")
        return _present(store, pack_row(store, code), with_lines=True)


def approve_pack(store: Store, actor: str, code: str) -> Payload:
    """Approve a generated pack; creator and generator are barred."""
    with store.transaction():
        row = pack_row(store, code)
        entity.require_row_status(
            row, "generated", f"pack {code} is {row['status']} and cannot be approved"
        )
        entity.require_second_person(
            row["created_by"], actor, "the pack creator cannot approve their own pack"
        )
        entity.require_second_person(
            row["generated_by"], actor, "the pack generator cannot approve their own pack"
        )
        stamp = format_instant(now_utc())
        store.execute(
            "UPDATE report_packs SET status = 'approved', approved_by = ?,"
            " approved_at = ?, updated_at = ? WHERE id = ?",
            (actor, stamp, stamp, row["id"]),
        )
        store.audit(actor, "pack.approve", "report_pack", code)
        return _present(store, pack_row(store, code), with_lines=False)


def _line_map(store: Store, row: Row) -> dict[tuple[str, str], Payload]:
    return {
        (str(line["section"]), str(line["metric"])): line for line in _lines(store, int(row["id"]))
    }


def compare_packs(store: Store, *, base_code: str, other_code: str) -> Payload:
    """Exact per-metric delta from the base pack to the other pack.

    Both packs must carry a snapshot. A metric present in only one
    pack reports a null delta rather than inventing a zero baseline.
    ``worsened`` names negative-direction metrics that moved up.
    """
    base = pack_row(store, base_code)
    other = pack_row(store, other_code)
    for row in (base, other):
        if row["status"] == "draft":
            raise ConflictError(
                f"pack {row['code']} is still a draft with no snapshot to compare",
                code="pack_not_generated",
            )
    base_lines = _line_map(store, base)
    other_lines = _line_map(store, other)
    deltas: list[Payload] = []
    worsened: list[str] = []
    changed = 0
    for section, metric in sorted(set(base_lines) | set(other_lines)):
        before = base_lines.get((section, metric))
        after = other_lines.get((section, metric))
        before_value = int(before["value"]) if before else None
        after_value = int(after["value"]) if after else None
        delta = (
            after_value - before_value
            if before_value is not None and after_value is not None
            else None
        )
        if delta:
            changed += 1
        if metric in _WORSENING and delta is not None and delta > 0:
            worsened.append(f"{section}.{metric}")
        deltas.append(
            {
                "section": section,
                "metric": metric,
                "unit": (after or before or {})["unit"],
                "base_value": before_value,
                "other_value": after_value,
                "delta": delta,
            }
        )
    return {
        "base": base["code"],
        "other": other["code"],
        "base_period": [base["period_start"], base["period_end"]],
        "other_period": [other["period_start"], other["period_end"]],
        "metric_count": len(deltas),
        "changed_count": changed,
        "worsened": worsened,
        "worsened_count": len(worsened),
        "deltas": deltas,
    }


def pack_audit(store: Store, code: str) -> Payload:
    """Audit-trail slice counts over the pack's own period."""
    row = pack_row(store, code)
    start_at, _ = day_bounds(parse_day(str(row["period_start"])))
    end_at, _ = day_bounds(parse_day(str(row["period_end"])))
    result = portfolio.audit_slice(store, start=start_at, end=end_at)
    result["pack"] = row["code"]
    result["pack_status"] = row["status"]
    return result
