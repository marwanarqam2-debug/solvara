"""Roaming partners, roaming usage and period settlements.

Split from ``ev_roaming`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ev_roaming``, which
import surface.
"""

from __future__ import annotations

import re

from solvara import entity
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, format_kwh, require_bp
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_code,
    require_name,
)

PARTNER_STATUSES = ("draft", "active", "suspended", "terminated")
USAGE_STATUSES = ("recorded", "verified", "settled", "void")

PARTNER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("suspended", "terminated"),
    "suspended": ("active", "terminated"),
    "terminated": (),
}
USAGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("verified", "void"),
    "verified": ("void",),
    "settled": (),
    "void": (),
}

_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")

_PARTNER_SPEC: entity.Spec = (
    "code",
    "name",
    "country_code",
    "commission_bp",
    entity.bp_field("commission_percent", "commission_bp"),
    "starts_on",
    "ends_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
partner_row = entity.row_lookup(
    "SELECT * FROM ev_roaming_partners", "ev_roaming_partners", "roaming partner"
)


def _partner_totals(store: Store, partner_id: object) -> Payload:
    totals = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS records,"
            " COALESCE(SUM(CASE WHEN status = 'recorded' THEN 1 ELSE 0 END), 0)"
            "   AS recorded,"
            " COALESCE(SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END), 0)"
            "   AS verified,"
            " COALESCE(SUM(CASE WHEN status IN ('verified','settled')"
            "   THEN energy_wh ELSE 0 END), 0) AS energy_wh,"
            " COALESCE(SUM(CASE WHEN status IN ('verified','settled')"
            "   THEN amount_cents ELSE 0 END), 0) AS gross_cents,"
            " COALESCE(SUM(CASE WHEN status IN ('verified','settled')"
            "   THEN commission_cents ELSE 0 END), 0) AS commission_cents"
            " FROM ev_roaming_usage WHERE partner_id = ?",
            (partner_id,),
        )
    )
    gross = int(totals["gross_cents"])
    commission = int(totals["commission_cents"])
    return {
        "usage_count": int(totals["records"]),
        "recorded_count": int(totals["recorded"]),
        "verified_count": int(totals["verified"]),
        "energy_wh": int(totals["energy_wh"]),
        "energy_kwh": format_kwh(int(totals["energy_wh"])),
        "gross_cents": gross,
        "commission_cents": commission,
        "net_cents": gross - commission,
        "net_usd": format_cents(gross - commission),
    }


def get_partner(store: Store, code: str) -> Payload:
    row = partner_row(store, code)
    return {**entity.present(row, _PARTNER_SPEC), **_partner_totals(store, row["id"])}


list_partners = entity.presenting_lister(
    "list_partners",
    "SELECT * FROM ev_roaming_partners",
    _PARTNER_SPEC,
    "ev_roaming_partners.code",
    (
        ("status", "ev_roaming_partners.status", choice_filter(PARTNER_STATUSES, "status")),
        ("country_code", "ev_roaming_partners.country_code", optional_code),
    ),
    get_partner,
)


def add_partner(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    country_code: str,
    commission_bp: int,
    starts_on: str,
    ends_on: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    name = require_name(name)
    country = country_code.strip().upper()
    if not _COUNTRY_RE.match(country):
        raise ValidationError(
            f"country_code is not a two-letter code: {country_code!r}",
            code="bad_country_code",
        )
    require_bp(commission_bp, "commission")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on") if ends_on else None
    if end is not None and end <= start:
        raise ValidationError("ends_on must be after starts_on", code="bad_period")
    with store.transaction():
        return entity.create_row(
            store,
            actor,
            table="ev_roaming_partners",
            label="roaming partner",
            values={
                "code": code,
                "name": name,
                "country_code": country,
                "commission_bp": commission_bp,
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat() if end else None,
                "status": "draft",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="roaming.partner_add",
            entity="roaming_partner",
            detail=f"{name} {country} from {start.isoformat()}",
            present_row=lambda s, c: get_partner(s, c),
        )
