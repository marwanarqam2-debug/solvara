"""Availability guarantees and liquidated damages (LDs).

A guarantee binds one contractor to a minimum capacity-weighted
availability at one site over a date period. It is drafted, activated
(refusing an overlapping active guarantee for the same site and
contractor), measured once the period has ended using the unioned,
rated-weighted method in ``availability.py``, and settled by a second
person: neither the creator nor the measurer may settle their own
numbers. Liquidated damages are the shortfall in basis points times
a per-basis-point rate in USD cents, capped when a cap was agreed;
meeting the guarantee settles at zero, never a bonus. Voiding is
possible until settlement, after which the record is final.
"""

from __future__ import annotations

from solvara import entity, validate, validity
from solvara.contractors import contractor_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day
from solvara.units import format_bp, format_cents, require_non_negative, require_positive

GUARANTEE_STATUSES = ("draft", "active", "settled", "void")

_SELECT = (
    "SELECT availability_guarantees.*, sites.code AS site_code,"
    " contractors.code AS contractor_code FROM availability_guarantees"
    " JOIN sites ON sites.id = availability_guarantees.site_id"
    " JOIN contractors ON contractors.id = availability_guarantees.contractor_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("contractor", "contractor_code"),
    "period_start",
    "period_end",
    "guaranteed_bp",
    ("guaranteed_percent", lambda r: format_bp(int(r["guaranteed_bp"]))),
    "ld_rate_cents_per_bp",
    ("ld_rate_usd_per_bp", lambda r: format_cents(int(r["ld_rate_cents_per_bp"]))),
    "ld_cap_cents",
    (
        "ld_cap_usd",
        lambda r: format_cents(int(r["ld_cap_cents"])) if r["ld_cap_cents"] is not None else None,
    ),
    "status",
    "measured_bp",
    (
        "measured_percent",
        lambda r: format_bp(int(r["measured_bp"])) if r["measured_bp"] is not None else None,
    ),
    "shortfall_bp",
    "ld_cents",
    ("ld_usd", lambda r: format_cents(int(r["ld_cents"])) if r["ld_cents"] is not None else None),
    "created_by",
    "measured_by",
    "measured_on",
    "settled_by",
    "settled_on",
    "note",
)
guarantee_row = entity.row_lookup(_SELECT, "availability_guarantees", "availability guarantee")


def ld_for_shortfall(shortfall_bp: int, rate_cents_per_bp: int, cap_cents: int | None) -> int:
    """Liquidated damages for a shortfall, capped when a cap applies."""
    uncapped = shortfall_bp * rate_cents_per_bp
    return min(uncapped, cap_cents) if cap_cents is not None else uncapped


def present_guarantee(row: Row) -> Payload:
    result = entity.present(row, _SPEC)
    start = parse_day(str(row["period_start"]))
    end = parse_day(str(row["period_end"]))
    result["period_days"] = (end - start).days
    shortfall = row["shortfall_bp"]
    result["ld_uncapped_cents"] = (
        int(shortfall) * int(row["ld_rate_cents_per_bp"]) if shortfall is not None else None
    )
    result["ld_capped"] = bool(
        row["ld_cents"] is not None
        and result["ld_uncapped_cents"] is not None
        and int(row["ld_cents"]) < int(result["ld_uncapped_cents"])
    )
    result["met"] = (
        bool(int(row["measured_bp"]) >= int(row["guaranteed_bp"]))
        if row["measured_bp"] is not None
        else None
    )
    return result


def add_guarantee(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    contractor_code: str,
    period_start: str,
    period_end: str,
    guaranteed_bp: int,
    ld_rate_cents_per_bp: int,
    ld_cap_cents: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    note = validate.optional_text(note, "note")
    if not 0 <= guaranteed_bp <= 10_000:
        raise ValidationError(
            "guaranteed availability must be between 0 and 100 percent",
            code="guarantee_out_of_range",
        )
    require_non_negative(ld_rate_cents_per_bp, "ld_rate")
    if ld_cap_cents is not None:
        require_positive(ld_cap_cents, "ld_cap")
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    validity.require_window(start, end, "guarantee period")
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        contractor = contractor_row(store, contractor_code)
        if contractor["status"] == "terminated":
            raise ConflictError(
                f"contractor {contractor_code} is terminated and cannot"
                " take on an availability guarantee",
                code="contractor_terminated",
            )
        entity.require_unique_code(store, "availability_guarantees", code, "availability guarantee")
        entity.insert_coded_row(
            store,
            actor,
            table="availability_guarantees",
            values={
                "code": code,
                "site_id": site["id"],
                "contractor_id": contractor["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "guaranteed_bp": guaranteed_bp,
                "ld_rate_cents_per_bp": ld_rate_cents_per_bp,
                "ld_cap_cents": ld_cap_cents,
                "status": "draft",
                "measured_bp": None,
                "shortfall_bp": None,
                "ld_cents": None,
                "created_by": actor,
                "measured_by": "",
                "measured_on": None,
                "settled_by": "",
                "settled_on": None,
                "note": note,
            },
            audit_action="guarantee.add",
            entity="availability_guarantee",
            detail=f"{contractor_code} at {site_code} {start}..{end}",
        )
        return present_guarantee(guarantee_row(store, code))


def activate_guarantee(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = guarantee_row(store, code)
        entity.require_status_change("availability guarantee", code, str(row["status"]), "active")
        if row["status"] != "draft":
            raise ConflictError(
                f"availability guarantee {code} cannot move from {row['status']} to active",
                code="bad_transition",
            )
        clash = store.fetch_one(
            "SELECT code FROM availability_guarantees WHERE site_id = ?"
            " AND contractor_id = ? AND status = 'active' AND id != ?"
            " AND period_start < ? AND ? < period_end LIMIT 1",
            (
                row["site_id"],
                row["contractor_id"],
                row["id"],
                row["period_end"],
                row["period_start"],
            ),
        )
        if clash is not None:
            raise ConflictError(
                f"contractor {row['contractor_code']} already holds active"
                f" guarantee {clash['code']} at {row['site_code']} over an"
                " overlapping period",
                code="guarantee_overlap",
            )
        store.execute(
            "UPDATE availability_guarantees SET status = 'active', updated_at = ? WHERE id = ?",
            (format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "guarantee.activate", "availability_guarantee", code)
        return present_guarantee(guarantee_row(store, code))


def void_guarantee(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = guarantee_row(store, code)
        entity.require_status_change("availability guarantee", code, str(row["status"]), "void")
        if row["status"] not in ("draft", "active"):
            raise ConflictError(
                f"availability guarantee {code} cannot move from {row['status']} to void",
                code="bad_transition",
            )
        store.execute(
            "UPDATE availability_guarantees SET status = 'void', updated_at = ? WHERE id = ?",
            (format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "guarantee.void", "availability_guarantee", code)
        return present_guarantee(guarantee_row(store, code))


def get_guarantee(store: Store, code: str, *, as_of: str | None = None) -> Payload:
    """One guarantee, with period progress when ``as_of`` is given.

    Progress is clamped to the period: before it starts nothing has
    elapsed, after it ends nothing remains, and ``phase`` names which
    side of the window the date falls on.
    """
    row = guarantee_row(store, code)
    result = present_guarantee(row)
    if as_of is None:
        return result
    day = parse_day(as_of, "as_of")
    start = parse_day(str(row["period_start"]))
    end = parse_day(str(row["period_end"]))
    elapsed = min(max((day - start).days, 0), (end - start).days)
    result["as_of"] = day.isoformat()
    result["elapsed_days"] = elapsed
    result["remaining_days"] = (end - start).days - elapsed
    result["phase"] = "before" if day < start else "after" if day >= end else "during"
    return result


def list_guarantees(
    store: Store,
    *,
    site_code: str | None = None,
    contractor_code: str | None = None,
    status: str | None = None,
) -> list[Payload]:
    site_filter = validate.optional_code(site_code, "site")
    contractor_filter = validate.optional_code(contractor_code, "contractor")
    status_filter = validate.optional_choice(status, GUARANTEE_STATUSES, "status")
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR contractors.code = ?)"
        " AND (? IS NULL OR availability_guarantees.status = ?)"
        " ORDER BY availability_guarantees.period_start, availability_guarantees.code",
        (
            site_filter,
            site_filter,
            contractor_filter,
            contractor_filter,
            status_filter,
            status_filter,
        ),
    )
    return [present_guarantee(row) for row in rows]
