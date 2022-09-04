"""Land leases and the rent payments they generate.

A lease binds one site to a landlord's parcel over a date window with
an annual rent that escalates by a fixed basis-point rate on each
anniversary. Rent is payable in advance: generating the schedule
creates one payment per monthly/quarterly/annual period, due on the
period's first day, and regeneration only fills gaps. Payments accept
partial amounts that accumulate; overpayment is refused, and waiving
a balance is a second person's decision with a recorded reason.
"""

from __future__ import annotations

from datetime import date

from solvara import contracts, entity, validate, validity
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import add_months, format_instant, now_utc, parse_day
from solvara.units import format_cents, half_up_div, require_non_negative, require_positive

LEASE_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
PAYMENT_FREQUENCIES = ("monthly", "quarterly", "annual")
PAYMENT_STATUSES = ("scheduled", "paid", "waived", "overdue")

_SELECT = (
    "SELECT land_leases.*, sites.code AS site_code FROM land_leases"
    " JOIN sites ON sites.id = land_leases.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "landlord",
    "parcel_ref",
    "area_m2",
    "starts_on",
    "ends_on",
    "annual_rent_cents",
    ("annual_rent_usd", lambda r: format_cents(int(r["annual_rent_cents"]))),
    "rent_escalation_bp",
    "payment_frequency",
    "status",
    "notice_period_days",
    ("renewal_option", lambda r: bool(r["renewal_option"])),
    "created_by",
    "note",
)
lease_row = entity.row_lookup(_SELECT, "land_leases", "land lease")

_PAYMENT_SELECT = (
    "SELECT lease_payments.*, land_leases.code AS lease_code,"
    " land_leases.landlord AS landlord, sites.code AS site_code"
    " FROM lease_payments"
    " JOIN land_leases ON land_leases.id = lease_payments.lease_id"
    " JOIN sites ON sites.id = land_leases.site_id"
)
payment_row = entity.row_lookup(_PAYMENT_SELECT, "lease_payments", "lease payment")


def _present_lease(store: Store, row: Row, as_of: date) -> Payload:
    result = entity.present(row, _SPEC)
    start = parse_day(str(row["starts_on"]))
    end = parse_day(str(row["ends_on"]))
    totals = store.fetch_one(
        "SELECT COALESCE(SUM(paid_cents), 0) AS paid,"
        " COALESCE(SUM(waived_cents), 0) AS waived,"
        " COALESCE(SUM(CASE WHEN status = 'scheduled'"
        " THEN amount_cents - paid_cents ELSE 0 END), 0) AS outstanding,"
        " MIN(CASE WHEN status = 'scheduled' AND amount_cents > paid_cents"
        " THEN due_on END) AS next_due, COUNT(*) AS payments"
        " FROM lease_payments WHERE lease_id = ?",
        (row["id"],),
    )
    totals = totals or {"paid": 0, "waived": 0, "outstanding": 0, "next_due": None, "payments": 0}
    deadline = validity.notice_deadline(end, int(row["notice_period_days"]))
    result["notice_deadline"] = deadline.isoformat()
    result["term_days"] = (end - start).days
    result["current_annual_rent_cents"] = validity.escalated_annual_cents(
        int(row["annual_rent_cents"]),
        int(row["rent_escalation_bp"]),
        validity.completed_years(start, min(as_of, end)),
    )
    result["paid_total_cents"] = int(totals["paid"])
    result["waived_total_cents"] = int(totals["waived"])
    result["outstanding_cents"] = int(totals["outstanding"])
    result["next_due_on"] = totals["next_due"]
    result["payments_count"] = int(totals["payments"])
    result["notice_due"] = row["status"] in ("active", "suspended") and deadline <= as_of < end
    return result


def add_lease(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    landlord: str,
    parcel_ref: str,
    area_m2: int,
    starts_on: str,
    ends_on: str,
    annual_rent_cents: int,
    rent_escalation_bp: int = 0,
    payment_frequency: str = "monthly",
    notice_period_days: int = 90,
    renewal_option: bool = False,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    landlord = validate.require_name(landlord, "landlord", max_len=120)
    parcel_ref = validate.require_name(parcel_ref, "parcel_ref", max_len=80)
    note = validate.optional_text(note, "note")
    require_positive(area_m2, "area_m2")
    require_non_negative(annual_rent_cents, "annual_rent")
    if not 0 <= rent_escalation_bp <= 10_000:
        raise ValidationError(
            "rent escalation must be between 0 and 100 percent", code="escalation_out_of_range"
        )
    frequency = validate.require_choice(payment_frequency, PAYMENT_FREQUENCIES, "frequency")
    if not 0 <= notice_period_days <= 3650:
        raise ValidationError(
            "notice period must be between 0 and 3650 days", code="notice_out_of_range"
        )
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    validity.require_window(start, end, "lease")
    stamp = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        entity.require_unique_code(store, "land_leases", code, "land lease")
        store.execute(
            "INSERT INTO land_leases(code, site_id, landlord, parcel_ref, area_m2,"
            " starts_on, ends_on, annual_rent_cents, rent_escalation_bp,"
            " payment_frequency, status, notice_period_days, renewal_option,"
            " created_by, note, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?)",
            (
                code,
                site["id"],
                landlord,
                parcel_ref,
                area_m2,
                start.isoformat(),
                end.isoformat(),
                annual_rent_cents,
                rent_escalation_bp,
                frequency,
                notice_period_days,
                int(renewal_option),
                actor,
                note,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "lease.add", "land_lease", code, f"{parcel_ref} from {landlord}")
        return _present_lease(store, lease_row(store, code), start)


def set_lease_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    status = validate.require_choice(status, LEASE_STATUSES, "status")
    effective = parse_day(on, "on") if on else None
    with store.transaction():
        row = lease_row(store, code)

        def guard() -> None:
            if status == "active":
                clash = entity.overlapping_code(
                    store,
                    "land_leases",
                    equals={"site_id": row["site_id"], "parcel_ref": row["parcel_ref"]},
                    statuses=("active", "suspended"),
                    row=row,
                )
                if clash is not None:
                    raise ConflictError(
                        f"parcel {row['parcel_ref']} at {row['site_code']} is"
                        f" already leased by {clash} over an overlapping window",
                        code="lease_overlap",
                    )
            if status == "expired" and (
                effective is None or effective < parse_day(str(row["ends_on"]))
            ):
                raise ConflictError(
                    f"lease {code} runs until {row['ends_on']}; pass --on"
                    " on or after that date to expire it",
                    code="not_ended",
                )
            if status == "terminated":
                if effective is None:
                    raise ValidationError(
                        "terminating a lease requires --on DATE", code="date_required"
                    )
                unpaid = store.fetch_one(
                    "SELECT code FROM lease_payments WHERE lease_id = ?"
                    " AND status = 'scheduled' AND amount_cents > paid_cents"
                    " AND due_on <= ? LIMIT 1",
                    (row["id"], effective.isoformat()),
                )
                if unpaid is not None:
                    raise ConflictError(
                        f"lease {code} has unpaid rent {unpaid['code']} due"
                        f" on or before {effective}; pay or waive it first",
                        code="unpaid_rent",
                    )
                future_row = store.fetch_one(
                    "SELECT COUNT(*) AS n FROM lease_payments WHERE lease_id = ?"
                    " AND status = 'scheduled' AND due_on > ?",
                    (row["id"], effective.isoformat()),
                )
                future = int(future_row["n"]) if future_row else 0
                store.execute(
                    "UPDATE lease_payments SET status = 'waived',"
                    " waived_cents = amount_cents - paid_cents,"
                    " waive_reason = 'lease terminated', updated_at = ?"
                    " WHERE lease_id = ? AND status = 'scheduled' AND due_on > ?",
                    (format_instant(now_utc()), row["id"], effective.isoformat()),
                )
                if future:
                    store.audit(
                        actor,
                        "lease.future_rent_waived",
                        "land_lease",
                        code,
                        f"{future} payments after {effective}",
                    )

        entity.apply_status_change(
            store,
            actor,
            table="land_leases",
            label="land lease",
            row=row,
            target=status,
            transitions=entity.DRAFT_LIFECYCLE,
            audit_action="lease.status",
            entity="land_lease",
            guard=guard,
        )
        return _present_lease(
            store, lease_row(store, code), effective or parse_day(str(row["starts_on"]))
        )


def get_lease(store: Store, code: str, *, as_of: str) -> Payload:
    return _present_lease(store, lease_row(store, code), parse_day(as_of, "as_of"))


def list_leases(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    status: str | None = None,
    landlord: str | None = None,
) -> list[Payload]:
    day = parse_day(as_of, "as_of")
    site_filter = validate.optional_code(site_code, "site")
    status_filter = validate.optional_choice(status, LEASE_STATUSES, "status")
    landlord_filter = validate.name_filter("landlord", max_len=120)(landlord)
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR land_leases.status = ?)"
        " AND (? IS NULL OR land_leases.landlord = ?)"
        " ORDER BY land_leases.ends_on, land_leases.code",
        (site_filter, site_filter, status_filter, status_filter, landlord_filter, landlord_filter),
    )
    return [_present_lease(store, row, day) for row in rows]


def rent_schedule(row: Row) -> list[Payload]:
    """The full rent schedule for a lease row, without writing anything.

    Each period is charged in advance on its first day. A full period
    costs the escalated annual rent times its share of a year
    (months/12), rounded half-up to whole cents per period; a final
    period truncated by the lease end is pro-rated by days against
    the full period it was cut from.
    """
    start = parse_day(str(row["starts_on"]))
    end = parse_day(str(row["ends_on"]))
    frequency = str(row["payment_frequency"])
    months = contracts.CYCLE_MONTHS[frequency]
    schedule: list[Payload] = []
    windows = contracts.period_windows(start, end, frequency)
    for index, (window_start, window_end) in enumerate(windows):
        annual = validity.escalated_annual_cents(
            int(row["annual_rent_cents"]),
            int(row["rent_escalation_bp"]),
            validity.completed_years(start, window_start),
        )
        full_end = add_months(start, (index + 1) * months)
        if window_end == full_end:
            amount = half_up_div(annual * months, 12)
        else:
            amount = half_up_div(
                annual * months * (window_end - window_start).days,
                12 * (full_end - window_start).days,
            )
        schedule.append(
            {
                "period_start": window_start.isoformat(),
                "period_end": window_end.isoformat(),
                "due_on": window_start.isoformat(),
                "lease_year": validity.completed_years(start, window_start) + 1,
                "annual_rent_cents": annual,
                "amount_cents": amount,
                "amount_usd": format_cents(amount),
            }
        )
    return schedule


def preview_schedule(store: Store, code: str) -> Payload:
    row = lease_row(store, code)
    schedule = rent_schedule(row)
    return {
        "lease": row["code"],
        "site": row["site_code"],
        "payment_frequency": row["payment_frequency"],
        "periods": schedule,
        "period_count": len(schedule),
        "total_cents": sum(int(item["amount_cents"]) for item in schedule),
    }
