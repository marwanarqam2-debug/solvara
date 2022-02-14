"""Tariffs, grid curtailment, and energy settlements in USD cents.

Settlement pricing is interval-level: each meter interval is priced at
the tariff valid at its end instant, grouped into lines per tariff, and
rounded half-up to whole cents once per line. A settlement over a
partial window (estimated/reset/straddling intervals) is created as a
draft flagged partial and cannot be finalized unless the finalizer
explicitly accepts the partial data. Finalizing requires a different
actor than the creator (segregation of duties).
"""

from __future__ import annotations

from datetime import datetime

from solvara import metering
from solvara.entity import Spec, present
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row, site_capacity
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, overlaps, parse_instant, require_period
from solvara.units import energy_value_cents, format_cents, format_kwh, require_non_negative
from solvara.validate import optional_text, require_choice, require_code

TARIFF_KINDS = ("export", "import")
SETTLEMENT_STATUSES = ("draft", "finalized", "void")


_TARIFF_SPEC: Spec = (
    ("code", "code"),
    ("site", "site_code"),
    ("kind", "kind"),
    ("price_micro_cents_per_kwh", "price_micro_cents_per_kwh"),
    ("valid_from", "valid_from"),
    ("valid_to", "valid_to"),
)


def _present_tariff(row: Row) -> Payload:
    return present(row, _TARIFF_SPEC)


def add_tariff(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    price_micro_cents_per_kwh: int,
    valid_from: str,
    valid_to: str | None = None,
) -> Payload:
    code = require_code(code)
    kind = require_choice(kind, TARIFF_KINDS, "kind")
    require_non_negative(price_micro_cents_per_kwh, "price")
    start = parse_instant(valid_from, "valid_from")
    end = parse_instant(valid_to, "valid_to") if valid_to else None
    if end is not None:
        require_period(start, end, "tariff validity")
    with store.transaction():
        site = get_site_row(store, site_code)
        if store.fetch_one("SELECT id FROM tariffs WHERE code = ?", (code,)) is not None:
            raise ConflictError(f"tariff code already exists: {code}", code="duplicate_code")
        existing = store.fetch_all(
            "SELECT * FROM tariffs WHERE site_id = ? AND kind = ?", (site["id"], kind)
        )
        for row in existing:
            other_start = parse_instant(str(row["valid_from"]))
            other_end = parse_instant(str(row["valid_to"])) if row["valid_to"] else None
            if _validity_overlaps(start, end, other_start, other_end):
                raise ConflictError(
                    f"tariff validity overlaps {row['code']} for {kind} at {site_code}",
                    code="tariff_overlap",
                )
        store.execute(
            "INSERT INTO tariffs(code, site_id, kind, price_micro_cents_per_kwh,"
            " valid_from, valid_to, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                site["id"],
                kind,
                price_micro_cents_per_kwh,
                format_instant(start),
                format_instant(end) if end else None,
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "tariff.add", "tariff", code, f"{kind} at {site_code}")
        return _present_tariff(_tariff_row(store, code))


def _validity_overlaps(
    a_start: datetime,
    a_end: datetime | None,
    b_start: datetime,
    b_end: datetime | None,
) -> bool:
    far = parse_instant("9999-12-31T00:00:00Z")
    return overlaps(a_start, a_end or far, b_start, b_end or far)


def _tariff_row(store: Store, code: str) -> Row:
    row = store.fetch_one(
        "SELECT tariffs.*, sites.code AS site_code FROM tariffs"
        " JOIN sites ON sites.id = tariffs.site_id WHERE tariffs.code = ?",
        (require_code(code),),
    )
    if row is None:
        raise NotFoundError(f"tariff not found: {code}", code="tariff_not_found")
    return row


def list_tariffs(store: Store, *, site_code: str | None = None) -> list[Payload]:
    site_code = require_code(site_code) if site_code is not None else None
    rows = store.fetch_all(
        "SELECT tariffs.*, sites.code AS site_code FROM tariffs"
        " JOIN sites ON sites.id = tariffs.site_id"
        " WHERE (? IS NULL OR sites.code = ?) ORDER BY tariffs.code",
        (site_code, site_code),
    )
    return [_present_tariff(row) for row in rows]


def _tariff_at(store: Store, site_id: int, kind: str, at: str) -> Row | None:
    return store.fetch_one(
        "SELECT * FROM tariffs WHERE site_id = ? AND kind = ?"
        " AND valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)",
        (site_id, kind, at, at),
    )


def add_curtailment(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    starts_at: str,
    ends_at: str,
    limit_w: int,
    reason: str = "",
) -> Payload:
    code = require_code(code)
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    require_period(start, end, "curtailment")
    require_non_negative(limit_w, "limit")
    reason = optional_text(reason, "reason")
    with store.transaction():
        site = get_site_row(store, site_code)
        if store.fetch_one("SELECT id FROM curtailments WHERE code = ?", (code,)) is not None:
            raise ConflictError(f"curtailment code already exists: {code}", code="duplicate_code")
        store.execute(
            "INSERT INTO curtailments(code, site_id, starts_at, ends_at, limit_w, reason,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                site["id"],
                format_instant(start),
                format_instant(end),
                limit_w,
                reason,
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "curtailment.add", "curtailment", code, f"at {site_code}")
        return _present_curtailment(_curtailment_row(store, code))


def _curtailment_row(store: Store, code: str) -> Row:
    row = store.fetch_one(
        "SELECT curtailments.*, sites.code AS site_code FROM curtailments"
        " JOIN sites ON sites.id = curtailments.site_id WHERE curtailments.code = ?",
        (require_code(code),),
    )
    if row is None:
        raise NotFoundError(f"curtailment not found: {code}", code="curtailment_not_found")
    return row


_CURTAILMENT_SPEC: Spec = (
    ("code", "code"),
    ("site", "site_code"),
    ("starts_at", "starts_at"),
    ("ends_at", "ends_at"),
    ("limit_w", "limit_w"),
    ("reason", "reason"),
    ("status", "status"),
)


def _present_curtailment(row: Row) -> Payload:
    return present(row, _CURTAILMENT_SPEC)


def cancel_curtailment(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = _curtailment_row(store, code)
        if row["status"] == "cancelled":
            raise ConflictError(
                f"curtailment {code} is already cancelled", code="already_in_status"
            )
        store.execute("UPDATE curtailments SET status = 'cancelled' WHERE id = ?", (row["id"],))
        store.audit(actor, "curtailment.cancel", "curtailment", str(row["code"]))
        return _present_curtailment(_curtailment_row(store, code))


def list_curtailments(store: Store, *, site_code: str | None = None) -> list[Payload]:
    site_code = require_code(site_code) if site_code is not None else None
    rows = store.fetch_all(
        "SELECT curtailments.*, sites.code AS site_code FROM curtailments"
        " JOIN sites ON sites.id = curtailments.site_id"
        " WHERE (? IS NULL OR sites.code = ?) ORDER BY curtailments.starts_at",
        (site_code, site_code),
    )
    return [_present_curtailment(row) for row in rows]


def effective_limit_w(store: Store, site_code: str, at: str) -> Payload:
    """Grid limit at an instant: min(site grid limit, active curtailments)."""
    site = get_site_row(store, site_code)
    moment = format_instant(parse_instant(at, "at"))
    rows = store.fetch_all(
        "SELECT code, limit_w FROM curtailments WHERE site_id = ? AND status = 'active'"
        " AND starts_at <= ? AND ends_at > ? ORDER BY limit_w",
        (site["id"], moment, moment),
    )
    limits = [int(site["grid_limit_w"])] + [int(row["limit_w"]) for row in rows]
    positive = [limit for limit in limits if limit > 0]
    return {
        "site": site["code"],
        "at": moment,
        "grid_limit_w": int(site["grid_limit_w"]),
        "curtailments": [str(row["code"]) for row in rows],
        "effective_limit_w": min(positive) if positive else 0,
    }


def curtailment_estimate(store: Store, code: str) -> Payload:
    """Upper-bound curtailed energy: (operating rated - limit)+ x duration.

    Labelled an estimate because actual generation during the window is
    weather-dependent; the bound assumes full rated output throughout.
    """
    row = _curtailment_row(store, code)
    capacity = site_capacity(store, str(row["site_code"]))
    operating_w = int(capacity["operating_rated_w"])
    excess_w = max(0, operating_w - int(row["limit_w"]))
    seconds = int(
        (parse_instant(str(row["ends_at"])) - parse_instant(str(row["starts_at"]))).total_seconds()
    )
    estimate_wh = excess_w * seconds // 3600
    return {
        "curtailment": row["code"],
        "site": row["site_code"],
        "operating_rated_w": operating_w,
        "limit_w": int(row["limit_w"]),
        "duration_seconds": seconds,
        "estimated_curtailed_wh": estimate_wh,
        "estimated_curtailed_kwh": format_kwh(estimate_wh),
        "estimate": True,
    }


def _present_settlement(store: Store, row: Row) -> Payload:
    lines = store.fetch_all(
        "SELECT tariff_code, kind, energy_wh, price_micro_cents_per_kwh, amount_cents"
        " FROM settlement_lines WHERE settlement_id = ? ORDER BY kind, tariff_code",
        (row["id"],),
    )
    return {
        "code": row["code"],
        "site": row["site_code"],
        "period_start": row["period_start"],
        "period_end": row["period_end"],
        "export_wh": row["export_wh"],
        "import_wh": row["import_wh"],
        "export_cents": row["export_cents"],
        "import_cents": row["import_cents"],
        "net_cents": row["net_cents"],
        "net_usd": format_cents(int(row["net_cents"])),
        "partial": bool(row["partial"]),
        "status": row["status"],
        "created_by": row["created_by"],
        "finalized_by": row["finalized_by"],
        "void_reason": row["void_reason"],
        "lines": [dict(line) for line in lines],
    }


def _settlement_row(store: Store, code: str) -> Row:
    row = store.fetch_one(
        "SELECT settlements.*, sites.code AS site_code FROM settlements"
        " JOIN sites ON sites.id = settlements.site_id WHERE settlements.code = ?",
        (require_code(code),),
    )
    if row is None:
        raise NotFoundError(f"settlement not found: {code}", code="settlement_not_found")
    return row


def get_settlement(store: Store, code: str) -> Payload:
    return _present_settlement(store, _settlement_row(store, code))


def create_settlement(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    period_start: str,
    period_end: str,
) -> Payload:
    code = require_code(code)
    start, end = parse_instant(period_start, "from"), parse_instant(period_end, "to")
    require_period(start, end, "settlement period")
    with store.transaction():
        site = get_site_row(store, site_code)
        if store.fetch_one("SELECT id FROM settlements WHERE code = ?", (code,)) is not None:
            raise ConflictError(f"settlement code already exists: {code}", code="duplicate_code")
        overlap = store.fetch_one(
            "SELECT code FROM settlements WHERE site_id = ? AND status != 'void'"
            " AND period_start < ? AND period_end > ?",
            (site["id"], format_instant(end), format_instant(start)),
        )
        if overlap is not None:
            raise ConflictError(
                f"settlement period overlaps {overlap['code']} at {site_code}",
                code="settlement_overlap",
            )
        totals: dict[str, int] = {}
        amounts: dict[str, int] = {}
        partial = False
        line_rows: list[tuple[str, str, int, int, int]] = []
        for kind in TARIFF_KINDS:
            intervals = metering.intervals_between(
                store, site_code=site_code, kind=kind, start=start, end=end
            )
            grouped: dict[str, tuple[int, int]] = {}
            for interval in intervals:
                tariff = _tariff_at(store, int(site["id"]), kind, str(interval["ends_at"]))
                if tariff is None:
                    raise ValidationError(
                        f"no {kind} tariff at {site_code} covers {interval['ends_at']}",
                        code="tariff_missing",
                    )
                energy, _ = grouped.get(str(tariff["code"]), (0, 0))
                grouped[str(tariff["code"])] = (
                    energy + int(interval["energy_wh"]),
                    int(tariff["price_micro_cents_per_kwh"]),
                )
                partial = partial or bool(interval["partial"])
            totals[kind] = sum(energy for energy, _ in grouped.values())
            amounts[kind] = 0
            for tariff_code, (energy, price) in sorted(grouped.items()):
                amount = energy_value_cents(energy, price)
                amounts[kind] += amount
                line_rows.append((tariff_code, kind, energy, price, amount))
        settlement_id = store.execute(
            "INSERT INTO settlements(code, site_id, period_start, period_end, export_wh,"
            " import_wh, export_cents, import_cents, net_cents, partial, status,"
            " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)",
            (
                code,
                site["id"],
                format_instant(start),
                format_instant(end),
                totals["export"],
                totals["import"],
                amounts["export"],
                amounts["import"],
                amounts["export"] - amounts["import"],
                1 if partial else 0,
                actor,
                format_instant(now_utc()),
            ),
        )
        for tariff_code, kind, energy, price, amount in line_rows:
            store.execute(
                "INSERT INTO settlement_lines(settlement_id, tariff_code, kind, energy_wh,"
                " price_micro_cents_per_kwh, amount_cents) VALUES (?, ?, ?, ?, ?, ?)",
                (settlement_id, tariff_code, kind, energy, price, amount),
            )
        store.audit(actor, "settlement.create", "settlement", code, f"at {site_code}")
        return _present_settlement(store, _settlement_row(store, code))


def finalize_settlement(
    store: Store, actor: str, code: str, *, accept_partial: bool = False
) -> Payload:
    with store.transaction():
        row = _settlement_row(store, code)
        if row["status"] != "draft":
            raise ConflictError(
                f"settlement {code} is {row['status']}, not draft", code="bad_transition"
            )
        if row["created_by"] == actor:
            raise ConflictError(
                "the creator cannot finalize their own settlement",
                code="segregation_of_duties",
            )
        if row["partial"] and not accept_partial:
            raise ConflictError(
                "settlement is based on partial metering data; pass --accept-partial"
                " to finalize anyway",
                code="partial_settlement",
            )
        store.execute(
            "UPDATE settlements SET status = 'finalized', finalized_by = ? WHERE id = ?",
            (actor, row["id"]),
        )
        store.audit(actor, "settlement.finalize", "settlement", str(row["code"]))
        return _present_settlement(store, _settlement_row(store, code))


def void_settlement(store: Store, actor: str, code: str, *, reason: str) -> Payload:
    reason = optional_text(reason, "reason")
    if not reason:
        raise ValidationError("voiding a settlement requires a reason", code="note_required")
    with store.transaction():
        row = _settlement_row(store, code)
        if row["status"] == "void":
            raise ConflictError(f"settlement {code} is already void", code="already_in_status")
        store.execute(
            "UPDATE settlements SET status = 'void', void_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(actor, "settlement.void", "settlement", str(row["code"]), reason)
        return _present_settlement(store, _settlement_row(store, code))


def list_settlements(store: Store, *, site_code: str | None = None) -> list[Payload]:
    site_code = require_code(site_code) if site_code is not None else None
    rows = store.fetch_all(
        "SELECT settlements.*, sites.code AS site_code FROM settlements"
        " JOIN sites ON sites.id = settlements.site_id"
        " WHERE (? IS NULL OR sites.code = ?) ORDER BY settlements.period_start",
        (site_code, site_code),
    )
    return [_present_settlement(store, row) for row in rows]
