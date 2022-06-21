"""Site access permits for visitors, contractors and deliveries.

Who is on site is a safety question, not a reception nicety: an
access permit is requested ahead, approved by someone other than the
requester, and checked in/out inside its validity window. Contractors
must have completed site induction before approval; visitors without
induction need a named escort. The on-site report is the muster list
— everyone currently checked in — and permits that were approved but
never used stay visible instead of expiring silently.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import format_instant, now_utc, parse_instant, require_period

ACCESS_KINDS = ("visitor", "contractor", "delivery")
ACCESS_STATUSES = (
    "requested",
    "approved",
    "checked_in",
    "checked_out",
    "denied",
    "cancelled",
)

_ACCESS_SELECT = (
    "SELECT access_permits.*, sites.code AS site_code FROM access_permits"
    " JOIN sites ON sites.id = access_permits.site_id"
)
_ACCESS_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "visitor_name",
    "company",
    "kind",
    "host",
    "escort_name",
    ("induction_completed", lambda r: bool(r["induction_completed"])),
    "valid_from",
    "valid_to",
    "status",
    "requested_by",
    "approved_by",
    "checked_in_at",
    "checked_out_at",
)
access_row = entity.row_lookup(_ACCESS_SELECT, "access_permits", "access permit")


def request_access(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    visitor_name: str,
    kind: str,
    host: str,
    valid_from: str,
    valid_to: str,
    company: str = "",
    escort_name: str = "",
    induction_completed: bool = False,
) -> Payload:
    code = validate.require_code(code)
    visitor_name = validate.require_name(visitor_name, "visitor_name", max_len=120)
    kind = validate.require_choice(kind, ACCESS_KINDS, "kind")
    host = validate.optional_text(host, "host", max_len=80)
    if not host:
        raise ValidationError("an access permit requires a host", code="note_required")
    start = parse_instant(valid_from, "valid_from")
    end = parse_instant(valid_to, "valid_to")
    require_period(start, end, "validity window")
    stamp = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code)
        entity.require_unique_code(store, "access_permits", code, "access permit")
        store.execute(
            "INSERT INTO access_permits(code, site_id, visitor_name, company, kind,"
            " host, escort_name, induction_completed, valid_from, valid_to, status,"
            " requested_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'requested', ?, ?, ?)",
            (
                code,
                site["id"],
                visitor_name,
                validate.optional_text(company, "company", max_len=120),
                kind,
                host,
                validate.optional_text(escort_name, "escort_name", max_len=80),
                1 if induction_completed else 0,
                format_instant(start),
                format_instant(end),
                actor,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "access.request", "access_permit", code, f"for {visitor_name}")
        return entity.present(access_row(store, code), _ACCESS_SPEC)


def approve_access(store: Store, actor: str, code: str) -> Payload:
    """Approve subject to induction/escort rules, not by requester."""
    with store.transaction():
        row = access_row(store, code)
        if row["status"] != "requested":
            raise ConflictError(
                f"access permit {code} is {row['status']}, not requested",
                code="bad_transition",
            )
        if row["requested_by"] == actor:
            raise ConflictError(
                "the requester cannot approve their own access permit",
                code="segregation_of_duties",
            )
        if row["kind"] == "contractor" and not row["induction_completed"]:
            raise ConflictError(
                "contractors must complete site induction before approval",
                code="induction_required",
            )
        if row["kind"] == "visitor" and not row["induction_completed"] and not row["escort_name"]:
            raise ConflictError(
                "an uninducted visitor requires a named escort",
                code="escort_required",
            )
        store.execute(
            "UPDATE access_permits SET status = 'approved', approved_by = ?,"
            " updated_at = ? WHERE id = ?",
            (actor, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "access.approve", "access_permit", str(row["code"]))
        return entity.present(access_row(store, code), _ACCESS_SPEC)


def _access_transition(
    store: Store, actor: str, code: str, *, allowed_from: tuple[str, ...], target: str
) -> Payload:
    with store.transaction():
        row = access_row(store, code)
        if str(row["status"]) not in allowed_from:
            raise ConflictError(
                f"access permit {code} cannot move from {row['status']} to {target}",
                code="bad_transition",
            )
        store.execute(
            "UPDATE access_permits SET status = ?, updated_at = ? WHERE id = ?",
            (target, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, f"access.{target}", "access_permit", str(row["code"]))
        return entity.present(access_row(store, code), _ACCESS_SPEC)


def deny_access(store: Store, actor: str, code: str) -> Payload:
    return _access_transition(store, actor, code, allowed_from=("requested",), target="denied")


def cancel_access(store: Store, actor: str, code: str) -> Payload:
    return _access_transition(
        store, actor, code, allowed_from=("requested", "approved"), target="cancelled"
    )


def check_in(store: Store, actor: str, code: str, *, at: str) -> Payload:
    """Check in inside the validity window; one live visit per person."""
    moment = parse_instant(at, "at")
    with store.transaction():
        row = access_row(store, code)
        if row["status"] != "approved":
            raise ConflictError(
                f"access permit {code} is {row['status']}, not approved",
                code="bad_transition",
            )
        if not (
            parse_instant(str(row["valid_from"])) <= moment < parse_instant(str(row["valid_to"]))
        ):
            raise ConflictError(
                f"check-in {format_instant(moment)} is outside the validity"
                f" window {row['valid_from']}..{row['valid_to']}",
                code="outside_validity",
            )
        live = store.fetch_one(
            "SELECT code FROM access_permits WHERE site_id = ?"
            " AND visitor_name = ? AND status = 'checked_in' LIMIT 1",
            (row["site_id"], row["visitor_name"]),
        )
        if live is not None:
            raise ConflictError(
                f"{row['visitor_name']} is already checked in on {live['code']}",
                code="already_on_site",
            )
        store.execute(
            "UPDATE access_permits SET status = 'checked_in', checked_in_at = ?,"
            " updated_at = ? WHERE id = ?",
            (format_instant(moment), format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "access.check_in", "access_permit", str(row["code"]))
        return entity.present(access_row(store, code), _ACCESS_SPEC)


def check_out(store: Store, actor: str, code: str, *, at: str) -> Payload:
    moment = parse_instant(at, "at")
    with store.transaction():
        row = access_row(store, code)
        if row["status"] != "checked_in":
            raise ConflictError(
                f"access permit {code} is {row['status']}, not checked in",
                code="bad_transition",
            )
        if moment < parse_instant(str(row["checked_in_at"])):
            raise ValidationError("check-out is before check-in", code="bad_period")
        store.execute(
            "UPDATE access_permits SET status = 'checked_out', checked_out_at = ?,"
            " updated_at = ? WHERE id = ?",
            (format_instant(moment), format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "access.check_out", "access_permit", str(row["code"]))
        return entity.present(access_row(store, code), _ACCESS_SPEC)


def get_access(store: Store, code: str) -> Payload:
    return entity.present(access_row(store, code), _ACCESS_SPEC)


list_access = entity.lister(
    "list_access",
    _ACCESS_SELECT,
    _ACCESS_SPEC,
    "access_permits.valid_from, access_permits.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("kind", "access_permits.kind", validate.choice_filter(ACCESS_KINDS, "kind")),
        (
            "status",
            "access_permits.status",
            validate.choice_filter(ACCESS_STATUSES, "status"),
        ),
    ),
)


def on_site_report(store: Store, *, site_code: str | None = None) -> Payload:
    """The muster list: everyone currently checked in, by site."""
    site_filter = validate.require_code(site_code, "site") if site_code else None
    rows = store.fetch_all(
        f"{_ACCESS_SELECT} WHERE access_permits.status = 'checked_in'"
        " AND (? IS NULL OR sites.code = ?)"
        " ORDER BY sites.code, access_permits.checked_in_at",
        (site_filter, site_filter),
    )
    people = [entity.present(row, _ACCESS_SPEC) for row in rows]
    by_site: dict[str, int] = {}
    for person in people:
        by_site[str(person["site"])] = by_site.get(str(person["site"]), 0) + 1
    return {"count": len(people), "by_site": by_site, "people": people}


def unused_permits(store: Store, *, as_of: str) -> Payload:
    """Approved permits whose window ended without a check-in."""
    moment = parse_instant(as_of, "as_of")
    rows = store.fetch_all(
        f"{_ACCESS_SELECT} WHERE access_permits.status = 'approved'"
        " AND access_permits.valid_to <= ? ORDER BY access_permits.valid_to",
        (format_instant(moment),),
    )
    permits = [entity.present(row, _ACCESS_SPEC) for row in rows]
    return {"as_of": format_instant(moment), "count": len(permits), "permits": permits}
