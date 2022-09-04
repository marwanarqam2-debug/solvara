"""Site permits: the consents a generation site operates under.

Distinct from safety permits (lockout on a work order), a site permit
is a planning, environmental, grid-connection, building or operating
consent issued by an authority for a whole site. Applications are
recorded before they are granted, conditions ride along with the
grant, and the compliance report answers the question that matters:
is every operating site actually holding a granted, unexpired
operating permit?
"""

from __future__ import annotations

from datetime import date

from solvara import entity, validate, validity
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day

PERMIT_KINDS = (
    "planning",
    "environmental",
    "grid_connection",
    "building",
    "operating",
    "other",
)
PERMIT_STATUSES = ("applied", "granted", "refused", "expired", "revoked")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "applied": ("granted", "refused"),
    "granted": ("expired", "revoked"),
    "refused": (),
    "expired": (),
    "revoked": (),
}

_SELECT = (
    "SELECT site_permits.*, sites.code AS site_code, sites.status AS site_status"
    " FROM site_permits JOIN sites ON sites.id = site_permits.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "kind",
    "authority",
    "reference",
    "issued_on",
    "expires_on",
    "status",
    "conditions",
    "created_by",
)
permit_row = entity.row_lookup(_SELECT, "site_permits", "site permit")


def _present(row: Row, as_of: date) -> Payload:
    result = entity.present(row, _SPEC)
    issued = parse_day(str(row["issued_on"])) if row["issued_on"] else None
    expires = parse_day(str(row["expires_on"])) if row["expires_on"] else None
    result["in_force"] = (
        row["status"] == "granted"
        and issued is not None
        and validity.in_window(issued, expires, as_of)
    )
    result["days_to_expiry"] = validity.days_until(expires, as_of)
    result["expiry"] = (
        validity.expiry_class(expires, as_of, 90) if row["status"] == "granted" else None
    )
    return result


def _check_dates(issued: date | None, expires: date | None) -> None:
    if expires is not None and issued is None:
        raise ValidationError("expires_on needs an issued_on to run from", code="issued_required")
    if issued is not None and expires is not None:
        validity.require_window(issued, expires, "site permit")


def add_permit(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    authority: str,
    reference: str,
    conditions: str = "",
    issued_on: str | None = None,
    expires_on: str | None = None,
) -> Payload:
    """Record a permit; with an issue date it starts granted, else applied."""
    code = validate.require_code(code)
    kind = validate.require_choice(kind, PERMIT_KINDS, "kind")
    authority = validate.require_name(authority, "authority", max_len=120)
    reference = validate.require_name(reference, "reference", max_len=80)
    issued = parse_day(issued_on, "issued_on") if issued_on else None
    expires = parse_day(expires_on, "expires_on") if expires_on else None
    _check_dates(issued, expires)
    conditions = validate.optional_text(conditions, "conditions", max_len=1000)
    stamp = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code)
        duplicate = store.fetch_one(
            "SELECT code FROM site_permits WHERE site_id = ? AND kind = ?"
            " AND reference = ? AND status IN ('applied', 'granted') LIMIT 1",
            (site["id"], kind, reference),
        )
        if duplicate is not None:
            raise ConflictError(
                f"{kind} permit reference {reference} at {site_code} is"
                f" already recorded as {duplicate['code']}",
                code="duplicate_permit_reference",
            )
        entity.require_unique_code(store, "site_permits", code, "site permit")
        store.execute(
            "INSERT INTO site_permits(code, site_id, kind, authority, reference,"
            " issued_on, expires_on, status, conditions, created_by,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                site["id"],
                kind,
                authority,
                reference,
                issued.isoformat() if issued else None,
                expires.isoformat() if expires else None,
                "granted" if issued else "applied",
                conditions,
                actor,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "sitepermit.add", "site_permit", code, f"{kind} {reference}")
        return _present(permit_row(store, code), issued or date(1970, 1, 1))


def set_permit_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    issued_on: str | None = None,
    expires_on: str | None = None,
    conditions: str | None = None,
    on: str | None = None,
) -> Payload:
    status = validate.require_choice(status, PERMIT_STATUSES, "status")
    effective = parse_day(on, "on") if on else None
    with store.transaction():
        row = permit_row(store, code)
        entity.check_transition("site permit", code, str(row["status"]), status, _TRANSITIONS)
        issued = (
            parse_day(issued_on, "issued_on")
            if issued_on
            else (parse_day(str(row["issued_on"])) if row["issued_on"] else None)
        )
        expires = (
            parse_day(expires_on, "expires_on")
            if expires_on
            else (parse_day(str(row["expires_on"])) if row["expires_on"] else None)
        )
        if status == "granted":
            if issued is None:
                raise ValidationError(
                    "granting a site permit requires --issued-on", code="issued_required"
                )
            _check_dates(issued, expires)
        if status == "expired" and (expires is None or effective is None or effective < expires):
            raise ConflictError(
                f"site permit {code} expires {row['expires_on']}; pass --on"
                " on or after that date to expire it",
                code="not_ended",
            )
        new_conditions = (
            validate.optional_text(conditions, "conditions", max_len=1000)
            if conditions is not None
            else str(row["conditions"])
        )
        store.execute(
            "UPDATE site_permits SET status = ?, issued_on = ?, expires_on = ?,"
            " conditions = ?, updated_at = ? WHERE id = ?",
            (
                status,
                issued.isoformat() if issued else None,
                expires.isoformat() if expires else None,
                new_conditions,
                format_instant(now_utc()),
                row["id"],
            ),
        )
        store.audit(actor, "sitepermit.status", "site_permit", code, f"{row['status']}->{status}")
        return _present(permit_row(store, code), effective or issued or date(1970, 1, 1))


def get_permit(store: Store, code: str, *, as_of: str) -> Payload:
    return _present(permit_row(store, code), parse_day(as_of, "as_of"))


def list_permits(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[Payload]:
    day = parse_day(as_of, "as_of")
    site_filter = validate.optional_code(site_code, "site")
    kind_filter = validate.optional_choice(kind, PERMIT_KINDS, "kind")
    status_filter = validate.optional_choice(status, PERMIT_STATUSES, "status")
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR site_permits.kind = ?)"
        " AND (? IS NULL OR site_permits.status = ?)"
        " ORDER BY site_permits.expires_on IS NULL, site_permits.expires_on,"
        " site_permits.code",
        (site_filter, site_filter, kind_filter, kind_filter, status_filter, status_filter),
    )
    return [_present(row, day) for row in rows]


def expiring_permits(store: Store, *, as_of: str, within_days: int = 90) -> Payload:
    """Granted permits lapsing soon, plus any already lapsed on paper."""
    validity.require_within_days(within_days)
    day = parse_day(as_of, "as_of")
    items = [
        permit
        for permit in list_permits(store, as_of=as_of, status="granted")
        if validity.expiry_class(
            parse_day(str(permit["expires_on"])) if permit["expires_on"] else None,
            day,
            within_days,
        )
        in ("lapsed", "expiring")
    ]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "count": len(items),
        "lapsed_count": sum(1 for item in items if item["expiry"] == "lapsed"),
        "permits": items,
    }


def compliance_report(store: Store, *, as_of: str) -> Payload:
    """Every operating site checked for a live operating permit.

    A site complies when a granted operating permit covers ``as_of``.
    Violations distinguish a permit that lapsed (renewal missed) from
    no granted operating permit at all (never consented, refused, or
    still only applied for).
    """
    day = parse_day(as_of, "as_of")
    sites = store.fetch_all("SELECT * FROM sites WHERE status = 'operating' ORDER BY code")
    violations: list[Payload] = []
    for site in sites:
        permits = store.fetch_all(
            "SELECT * FROM site_permits WHERE site_id = ? AND kind = 'operating'"
            " ORDER BY issued_on DESC, code",
            (site["id"],),
        )
        live = [
            permit
            for permit in permits
            if permit["status"] == "granted"
            and permit["issued_on"]
            and validity.in_window(
                parse_day(str(permit["issued_on"])),
                parse_day(str(permit["expires_on"])) if permit["expires_on"] else None,
                day,
            )
        ]
        if live:
            continue
        lapsed = [
            permit
            for permit in permits
            if permit["status"] == "granted"
            and permit["expires_on"]
            and parse_day(str(permit["expires_on"])) <= day
        ]
        violations.append(
            {
                "site": site["code"],
                "reason": "operating_permit_lapsed" if lapsed else "no_operating_permit",
                "permit": lapsed[0]["code"] if lapsed else None,
                "expires_on": lapsed[0]["expires_on"] if lapsed else None,
                "recorded_permits": [str(permit["code"]) for permit in permits],
            }
        )
    return {
        "as_of": day.isoformat(),
        "operating_sites": len(sites),
        "compliant_sites": len(sites) - len(violations),
        "violation_count": len(violations),
        "violations": violations,
    }
