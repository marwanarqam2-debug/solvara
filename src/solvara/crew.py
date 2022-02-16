"""Crew members, certifications, shift scheduling and spare-part use.

Scheduling rules: no overlapping shifts for one person, at least 11
hours rest between shifts, shifts at most 12 hours, and duties that
require a certification (electrical, height work, battery work) need a
certification valid on the shift start date. Spare parts are recorded
only as consumption against a work order — this is not a stock system.
"""

from __future__ import annotations

from datetime import timedelta

from solvara.entity import Spec, present, present_all
from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, overlaps, parse_day, parse_instant
from solvara.units import require_positive
from solvara.validate import optional_text, require_choice, require_code, require_name

CREW_ROLES = ("operator", "electrician", "technician", "supervisor")
CERT_KINDS = (
    "electrical",
    "working_at_height",
    "lockout_tagout",
    "battery",
    "wind_turbine",
    "solar_array",
)
DUTIES = ("operations", "electrical", "height_work", "battery_work")
DUTY_CERT: dict[str, str | None] = {
    "operations": None,
    "electrical": "electrical",
    "height_work": "working_at_height",
    "battery_work": "battery",
}
MIN_REST = timedelta(hours=11)
MAX_SHIFT = timedelta(hours=12)


def _must(row: Row | None) -> Row:
    if row is None:  # pragma: no cover - row was just written in this transaction
        raise NotFoundError("record vanished after write", code="not_found")
    return row


_CREW_SPEC: Spec = (
    ("code", "code"),
    ("name", "name"),
    ("role", "role"),
    ("status", "status"),
    ("home_site", "home_site_code"),
)
_CREW_SELECT = (
    "SELECT crew_members.*, sites.code AS home_site_code FROM crew_members"
    " LEFT JOIN sites ON sites.id = crew_members.home_site_id"
)


def _crew_row(store: Store, code: str) -> Row:
    row = store.fetch_one(f"{_CREW_SELECT} WHERE crew_members.code = ?", (require_code(code),))
    if row is None:
        raise NotFoundError(f"crew member not found: {code}", code="crew_not_found")
    return row


def add_crew(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    role: str,
    home_site_code: str | None = None,
) -> Payload:
    code = require_code(code)
    name = require_name(name)
    role = require_choice(role, CREW_ROLES, "role")
    now = format_instant(now_utc())
    with store.transaction():
        home_site_id = None
        if home_site_code is not None:
            home_site_id = int(get_site_row(store, home_site_code)["id"])
        if store.fetch_one("SELECT id FROM crew_members WHERE code = ?", (code,)):
            raise ConflictError(f"crew code already exists: {code}", code="duplicate_code")
        store.execute(
            "INSERT INTO crew_members(code, name, role, status, home_site_id,"
            " created_at, updated_at) VALUES (?, ?, ?, 'active', ?, ?, ?)",
            (code, name, role, home_site_id, now, now),
        )
        store.audit(actor, "crew.add", "crew", code, role)
        return present(_crew_row(store, code), _CREW_SPEC)


def set_crew_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = require_choice(status, ("active", "inactive"), "status")
    with store.transaction():
        row = _crew_row(store, code)
        if row["status"] == status:
            raise ConflictError(f"crew {code} is already {status}", code="already_in_status")
        store.execute(
            "UPDATE crew_members SET status = ?, updated_at = ? WHERE id = ?",
            (status, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "crew.status", "crew", str(row["code"]), status)
        return present(_crew_row(store, code), _CREW_SPEC)


def list_crew(store: Store, *, status: str | None = None) -> list[Payload]:
    status = (
        require_choice(status, ("active", "inactive"), "status") if status is not None else None
    )
    rows = store.fetch_all(
        _CREW_SELECT + " WHERE (? IS NULL OR crew_members.status = ?)"
        " ORDER BY crew_members.code",
        (status, status),
    )
    return present_all(rows, _CREW_SPEC)


_CERT_SPEC: Spec = (
    ("code", "code"),
    ("crew", "crew_code"),
    ("kind", "kind"),
    ("issued_on", "issued_on"),
    ("expires_on", "expires_on"),
)


def add_certification(
    store: Store,
    actor: str,
    *,
    code: str,
    crew_code: str,
    kind: str,
    issued_on: str,
    expires_on: str,
) -> Payload:
    code = require_code(code)
    kind = require_choice(kind, CERT_KINDS, "kind")
    issued, expires = parse_day(issued_on, "issued_on"), parse_day(expires_on, "expires_on")
    if expires <= issued:
        raise ValidationError("certification expiry must be after issue", code="bad_period")
    with store.transaction():
        crew = _crew_row(store, crew_code)
        if store.fetch_one("SELECT id FROM certifications WHERE code = ?", (code,)):
            raise ConflictError(f"certification code already exists: {code}", code="duplicate_code")
        store.execute(
            "INSERT INTO certifications(code, crew_id, kind, issued_on, expires_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                crew["id"],
                kind,
                issued.isoformat(),
                expires.isoformat(),
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "cert.add", "certification", code, f"{kind} for {crew_code}")
        row = store.fetch_one(
            "SELECT certifications.*, crew_members.code AS crew_code FROM certifications"
            " JOIN crew_members ON crew_members.id = certifications.crew_id"
            " WHERE certifications.code = ?",
            (code,),
        )
        return present(_must(row), _CERT_SPEC)


def list_certifications(store: Store, *, crew_code: str | None = None) -> list[Payload]:
    crew_code = require_code(crew_code) if crew_code is not None else None
    rows = store.fetch_all(
        "SELECT certifications.*, crew_members.code AS crew_code FROM certifications"
        " JOIN crew_members ON crew_members.id = certifications.crew_id"
        " WHERE (? IS NULL OR crew_members.code = ?) ORDER BY certifications.expires_on",
        (crew_code, crew_code),
    )
    return present_all(rows, _CERT_SPEC)


def expiring_certifications(store: Store, *, within_days: int, as_of: str) -> list[Payload]:
    require_positive(within_days, "within_days")
    start = parse_day(as_of, "as_of")
    end = start + timedelta(days=within_days)
    rows = store.fetch_all(
        "SELECT certifications.*, crew_members.code AS crew_code FROM certifications"
        " JOIN crew_members ON crew_members.id = certifications.crew_id"
        " WHERE certifications.expires_on >= ? AND certifications.expires_on <= ?"
        " ORDER BY certifications.expires_on",
        (start.isoformat(), end.isoformat()),
    )
    return present_all(rows, _CERT_SPEC)


_SHIFT_SPEC: Spec = (
    ("code", "code"),
    ("crew", "crew_code"),
    ("site", "site_code"),
    ("duty", "duty"),
    ("starts_at", "starts_at"),
    ("ends_at", "ends_at"),
    ("status", "status"),
)
_SHIFT_SELECT = (
    "SELECT shifts.*, crew_members.code AS crew_code, sites.code AS site_code"
    " FROM shifts JOIN crew_members ON crew_members.id = shifts.crew_id"
    " JOIN sites ON sites.id = shifts.site_id"
)


def add_shift(
    store: Store,
    actor: str,
    *,
    code: str,
    crew_code: str,
    site_code: str,
    duty: str,
    starts_at: str,
    ends_at: str,
) -> Payload:
    code = require_code(code)
    duty = require_choice(duty, DUTIES, "duty")
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    if end <= start:
        raise ValidationError("shift end must be after start", code="bad_period")
    if end - start > MAX_SHIFT:
        raise ConflictError("shift exceeds the 12-hour maximum", code="shift_too_long")
    with store.transaction():
        crew = _crew_row(store, crew_code)
        if crew["status"] != "active":
            raise ConflictError(f"crew {crew_code} is inactive", code="crew_inactive")
        site = get_site_row(store, site_code)
        if store.fetch_one("SELECT id FROM shifts WHERE code = ?", (code,)):
            raise ConflictError(f"shift code already exists: {code}", code="duplicate_code")
        required_cert = DUTY_CERT[duty]
        if required_cert is not None:
            valid = store.fetch_one(
                "SELECT code FROM certifications WHERE crew_id = ? AND kind = ?"
                " AND issued_on <= ? AND expires_on >= ?",
                (crew["id"], required_cert, start.date().isoformat(), start.date().isoformat()),
            )
            if valid is None:
                raise ConflictError(
                    f"duty {duty} requires a valid {required_cert} certification",
                    code="certification_required",
                )
        existing = store.fetch_all(
            "SELECT * FROM shifts WHERE crew_id = ? AND status = 'scheduled'",
            (crew["id"],),
        )
        for row in existing:
            other_start = parse_instant(str(row["starts_at"]))
            other_end = parse_instant(str(row["ends_at"]))
            if overlaps(start, end, other_start, other_end):
                raise ConflictError(
                    f"shift overlaps {row['code']} for {crew_code}", code="shift_overlap"
                )
            gap = max(start - other_end, other_start - end)
            if gap < MIN_REST:
                raise ConflictError(
                    f"less than 11 hours rest around shift {row['code']}",
                    code="rest_violation",
                )
        store.execute(
            "INSERT INTO shifts(code, crew_id, site_id, duty, starts_at, ends_at, status,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, 'scheduled', ?)",
            (
                code,
                crew["id"],
                site["id"],
                duty,
                format_instant(start),
                format_instant(end),
                format_instant(now_utc()),
            ),
        )
        store.audit(actor, "shift.add", "shift", code, f"{crew_code} {duty}")
        row = store.fetch_one(f"{_SHIFT_SELECT} WHERE shifts.code = ?", (code,))
        return present(_must(row), _SHIFT_SPEC)


def cancel_shift(store: Store, actor: str, code: str) -> Payload:
    with store.transaction():
        row = store.fetch_one(f"{_SHIFT_SELECT} WHERE shifts.code = ?", (require_code(code),))
        if row is None:
            raise NotFoundError(f"shift not found: {code}", code="shift_not_found")
        if row["status"] == "cancelled":
            raise ConflictError(f"shift {code} is already cancelled", code="already_in_status")
        store.execute("UPDATE shifts SET status = 'cancelled' WHERE id = ?", (row["id"],))
        store.audit(actor, "shift.cancel", "shift", str(row["code"]))
        updated = store.fetch_one(f"{_SHIFT_SELECT} WHERE shifts.code = ?", (code,))
        return present(_must(updated), _SHIFT_SPEC)


def list_shifts(
    store: Store, *, crew_code: str | None = None, site_code: str | None = None
) -> list[Payload]:
    crew_code = require_code(crew_code) if crew_code is not None else None
    site_code = require_code(site_code) if site_code is not None else None
    rows = store.fetch_all(
        _SHIFT_SELECT + " WHERE (? IS NULL OR crew_members.code = ?)"
        " AND (? IS NULL OR sites.code = ?) ORDER BY shifts.starts_at",
        (crew_code, crew_code, site_code, site_code),
    )
    return present_all(rows, _SHIFT_SPEC)


# --- spare parts (consumption only) ------------------------------------

_PART_SPEC: Spec = (("code", "code"), ("name", "name"), ("unit", "unit"))


def add_part(store: Store, actor: str, *, code: str, name: str, unit: str = "each") -> Payload:
    code = require_code(code)
    name = require_name(name)
    unit = require_name(unit, "unit", max_len=32)
    with store.transaction():
        if store.fetch_one("SELECT id FROM spare_parts WHERE code = ?", (code,)):
            raise ConflictError(f"part code already exists: {code}", code="duplicate_code")
        store.execute(
            "INSERT INTO spare_parts(code, name, unit, created_at) VALUES (?, ?, ?, ?)",
            (code, name, unit, format_instant(now_utc())),
        )
        store.audit(actor, "part.add", "part", code, name)
        row = store.fetch_one("SELECT * FROM spare_parts WHERE code = ?", (code,))
        return present(_must(row), _PART_SPEC)


def list_parts(store: Store) -> list[Payload]:
    return present_all(store.fetch_all("SELECT * FROM spare_parts ORDER BY code"), _PART_SPEC)


def consume_part(
    store: Store,
    actor: str,
    *,
    work_order_code: str,
    part_code: str,
    quantity: int,
    note: str = "",
) -> Payload:
    require_positive(quantity, "quantity")
    with store.transaction():
        work = store.fetch_one(
            "SELECT work_orders.*, assets.code AS asset_code FROM work_orders"
            " JOIN assets ON assets.id = work_orders.asset_id WHERE work_orders.code = ?",
            (require_code(work_order_code),),
        )
        if work is None:
            raise NotFoundError(
                f"work order not found: {work_order_code}", code="work_order_not_found"
            )
        if work["status"] in ("completed", "cancelled"):
            raise ConflictError(
                f"work order {work_order_code} is {work['status']}", code="work_closed"
            )
        part = store.fetch_one(
            "SELECT * FROM spare_parts WHERE code = ?", (require_code(part_code),)
        )
        if part is None:
            raise NotFoundError(f"part not found: {part_code}", code="part_not_found")
        store.execute(
            "INSERT INTO part_consumption(work_order_id, part_id, quantity, note, actor,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                work["id"],
                part["id"],
                quantity,
                optional_text(note, "note"),
                actor,
                format_instant(now_utc()),
            ),
        )
        store.audit(
            actor,
            "part.consume",
            "work_order",
            work_order_code,
            f"{quantity} x {part_code}",
        )
        return {
            "work_order": work_order_code,
            "asset": work["asset_code"],
            "part": part_code,
            "quantity": quantity,
            "unit": part["unit"],
        }


def consumption_report(store: Store, *, work_order_code: str | None = None) -> list[Payload]:
    work_order_code = require_code(work_order_code) if work_order_code is not None else None
    rows = store.fetch_all(
        "SELECT work_orders.code AS work_order, assets.code AS asset,"
        " spare_parts.code AS part, spare_parts.unit AS unit,"
        " SUM(part_consumption.quantity) AS quantity"
        " FROM part_consumption"
        " JOIN work_orders ON work_orders.id = part_consumption.work_order_id"
        " JOIN assets ON assets.id = work_orders.asset_id"
        " JOIN spare_parts ON spare_parts.id = part_consumption.part_id"
        " WHERE (? IS NULL OR work_orders.code = ?)"
        " GROUP BY work_orders.code, assets.code, spare_parts.code, spare_parts.unit"
        " ORDER BY work_orders.code, spare_parts.code",
        (work_order_code, work_order_code),
    )
    return [dict(row) for row in rows]
