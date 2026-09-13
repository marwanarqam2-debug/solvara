"""EV charging tariffs and time-of-use price bands.

Split from ``ev_tariffs`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``ev_tariffs``, which
import surface.
"""

from __future__ import annotations

from solvara import entity
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import require_non_negative
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

TARIFF_KINDS = ("retail", "fleet", "roaming")
TARIFF_STATUSES = entity.DRAFT_ACTIVE_STATUSES
BAND_STATUSES = ("active", "retired")

TARIFF_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
BAND_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": (),
}

_TARIFF_SELECT = (
    "SELECT ev_tariffs.*, sites.code AS site_code FROM ev_tariffs"
    " JOIN sites ON sites.id = ev_tariffs.site_id"
)
_TARIFF_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "kind",
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "export_price_micro_cents_per_kwh",
    entity.price_field(
        "export_price_usd_per_kwh", "export_price_micro_cents_per_kwh", optional=True
    ),
    "session_fee_cents",
    entity.cents_field("session_fee_usd", "session_fee_cents"),
    "valid_from",
    "valid_to",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
tariff_row = entity.row_lookup(_TARIFF_SELECT, "ev_tariffs", "ev tariff")


def _tariff_totals(store: Store, tariff_id: object) -> Payload:
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ev_tariff_bands WHERE tariff_id = ?"
            "   AND status = 'active') AS active_bands,"
            " (SELECT COUNT(*) FROM charging_sessions"
            "   WHERE tariff_reference = (SELECT code FROM ev_tariffs"
            "     WHERE id = ?)) AS sessions",
            (tariff_id, tariff_id),
        )
    )
    return {
        "active_bands": int(counts["active_bands"]),
        "session_count": int(counts["sessions"]),
    }


def get_tariff(store: Store, code: str) -> Payload:
    row = tariff_row(store, code)
    return {**entity.present(row, _TARIFF_SPEC), **_tariff_totals(store, row["id"])}


list_tariffs = entity.presenting_lister(
    "list_tariffs",
    _TARIFF_SELECT,
    _TARIFF_SPEC,
    "ev_tariffs.valid_from, ev_tariffs.code",
    (
        ("site_code", "sites.code", optional_code),
        ("kind", "ev_tariffs.kind", choice_filter(TARIFF_KINDS, "kind")),
        ("status", "ev_tariffs.status", choice_filter(TARIFF_STATUSES, "status")),
    ),
    get_tariff,
)


def add_tariff(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    price_micro_cents_per_kwh: int,
    export_price_micro_cents_per_kwh: int | None = None,
    session_fee_cents: int = 0,
    valid_from: str,
    valid_to: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    kind = require_choice(kind, TARIFF_KINDS, "kind")
    require_non_negative(price_micro_cents_per_kwh, "price")
    if export_price_micro_cents_per_kwh is not None:
        require_non_negative(export_price_micro_cents_per_kwh, "export_price")
    require_non_negative(session_fee_cents, "session_fee")
    start = parse_day(valid_from, "valid_from")
    end = parse_day(valid_to, "valid_to") if valid_to else None
    if end is not None and end <= start:
        raise ValidationError("valid_to must be after valid_from", code="bad_period")
    with store.transaction():
        site = require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ev_tariffs",
            label="ev tariff",
            values={
                "code": code,
                "site_id": site["id"],
                "kind": kind,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "export_price_micro_cents_per_kwh": export_price_micro_cents_per_kwh,
                "session_fee_cents": session_fee_cents,
                "valid_from": start.isoformat(),
                "valid_to": end.isoformat() if end else None,
                "status": "draft",
                "created_by": actor,
                "note": optional_text(note, "note"),
            },
            audit_action="evtariff.add",
            entity="ev_tariff",
            detail=f"{kind} at {site_code} from {start.isoformat()}",
            present_row=lambda s, c: get_tariff(s, c),
        )
