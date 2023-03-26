"""Emissions inventory: scope 1/2/3 entries per site and month.

One row per (site, period, scope, category); quantities are stored
as milli-tCO2e so fractional tonnes stay exact. Entries start as
``draft``, a second person verifies them, and ``locked`` rows are
the audited record — locked entries can neither reopen nor be
restated, corrections land as a new category row in a later period.
Only verified/locked rows count toward the net position report;
drafts are surfaced there as partial, never silently included.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row, require_open_site
from solvara.store import Store
from solvara.timeutil import now_utc, parse_day, parse_month
from solvara.units import require_non_negative

SCOPES = (1, 2, 3)
STATUSES = ("draft", "verified", "locked")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("verified",),
    "verified": ("draft", "locked"),
    "locked": (),
}

_SELECT = (
    "SELECT emissions_inventory.*, sites.code AS site_code FROM emissions_inventory"
    " JOIN sites ON sites.id = emissions_inventory.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "period",
    "scope",
    "category",
    "tco2e_milli",
    entity.milli_field("tco2e", "tco2e_milli"),
    "methodology",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    "note",
    "created_at",
)
entry_row = entity.row_lookup(_SELECT, "emissions_inventory", "emissions entry")
get_entry = entity.presenter(entry_row, _SPEC)


def _period_filter(text: str | None) -> str | None:
    if text is None:
        return None
    parse_month(text, "period")
    return text.strip()


def _scope_filter(text: str | None) -> str | None:
    if text is None:
        return None
    if text.strip() not in ("1", "2", "3"):
        raise ValidationError(f"scope must be 1, 2 or 3: {text!r}", code="bad_scope")
    return text.strip()


list_entries = entity.lister(
    "list_entries",
    _SELECT,
    _SPEC,
    "emissions_inventory.period, sites.code, emissions_inventory.scope,"
    " emissions_inventory.category",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("period", "emissions_inventory.period", _period_filter),
        ("scope", "emissions_inventory.scope", _scope_filter),
        ("status", "emissions_inventory.status", validate.choice_filter(STATUSES, "status")),
    ),
)


def require_scope(scope: int) -> int:
    if scope not in SCOPES:
        raise ValidationError(f"scope must be 1, 2 or 3: {scope}", code="bad_scope")
    return scope


def add_entry(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    period: str,
    scope: int,
    category: str,
    tco2e_milli: int,
    methodology: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    parse_month(period, "period")
    period = period.strip()
    require_scope(scope)
    category = validate.require_name(category, "category", max_len=80)
    require_non_negative(tco2e_milli, "tco2e")
    methodology = validate.optional_text(methodology, "methodology")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = require_open_site(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM emissions_inventory"
            " WHERE site_id = ? AND period = ? AND scope = ? AND category = ?",
            (site["id"], period, scope, category),
        )
        if clash is not None:
            raise ConflictError(
                f"emissions entry {clash['code']} already covers {site_code}"
                f" {period} scope {scope} {category}",
                code="duplicate_emissions_entry",
            )
        return entity.create_row(
            store,
            actor,
            table="emissions_inventory",
            label="emissions entry",
            values={
                "code": code,
                "site_id": site["id"],
                "period": period,
                "scope": scope,
                "category": category,
                "tco2e_milli": tco2e_milli,
                "methodology": methodology,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="emissions.add",
            entity="emissions_entry",
            detail=f"{site_code} {period} scope {scope} {category}",
            lookup=entry_row,
            spec=_SPEC,
        )


def set_entry_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """Draft -> verified (second person) -> locked; verified may reopen."""
    target = validate.require_choice(status, STATUSES, "status")
    day = now_utc().date().isoformat()
    if on:
        day = parse_day(on, "verified_on").isoformat()
    with store.transaction():
        row = entry_row(store, code)
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"emissions entry {code} was created by {actor};" " a second person must verify it",
            )
        entity.apply_status_change(
            store,
            actor,
            table="emissions_inventory",
            label="emissions entry",
            row=row,
            target=target,
            transitions=TRANSITIONS,
            audit_action="emissions.status",
            entity="emissions_entry",
            extra=(
                {"verified_by": actor, "verified_on": day}
                if target == "verified"
                else {"verified_by": None, "verified_on": None}
                if target == "draft"
                else {}
            ),
        )
        return get_entry(store, code)


def site_period_totals(store: Store, site_code: str | None, period: str) -> dict[str, int]:
    """Verified/locked and draft milli-tCO2e for one period (one site or all)."""
    site_id: int | None = None
    if site_code is not None:
        site_id = int(get_site_row(store, site_code)["id"])
    row = store.fetch_one(
        "SELECT"
        " COALESCE(SUM(CASE WHEN status IN ('verified','locked')"
        "   THEN tco2e_milli ELSE 0 END), 0) AS counted,"
        " COALESCE(SUM(CASE WHEN status = 'draft' THEN tco2e_milli ELSE 0 END), 0)"
        "   AS draft,"
        " COALESCE(SUM(CASE WHEN scope = 1 AND status IN ('verified','locked')"
        "   THEN tco2e_milli ELSE 0 END), 0) AS scope_1,"
        " COALESCE(SUM(CASE WHEN scope = 2 AND status IN ('verified','locked')"
        "   THEN tco2e_milli ELSE 0 END), 0) AS scope_2,"
        " COALESCE(SUM(CASE WHEN scope = 3 AND status IN ('verified','locked')"
        "   THEN tco2e_milli ELSE 0 END), 0) AS scope_3"
        " FROM emissions_inventory WHERE period = ? AND (? IS NULL OR site_id = ?)",
        (period, site_id, site_id),
    )
    totals = entity.require_written(row)
    return {key: int(totals[key]) for key in ("counted", "draft", "scope_1", "scope_2", "scope_3")}
