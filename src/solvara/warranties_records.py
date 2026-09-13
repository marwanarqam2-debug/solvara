"""Asset warranties and claims against them.

Split from ``warranties`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``warranties``, which
import surface.
"""

from __future__ import annotations

from datetime import date

from solvara import assets, entity, validate
from solvara.entity_lifecycle import TransitionSpec, transitioner
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import now_stamp, parse_day
from solvara.units import require_positive
from solvara.validity import horizon_day

WARRANTY_KINDS = ("parts", "labour", "full", "performance")
CLAIM_STATUSES = ("draft", "submitted", "approved", "rejected", "settled", "withdrawn")

_WARRANTY_SELECT = (
    "SELECT warranties.*, assets.code AS asset_code, sites.code AS site_code"
    " FROM warranties JOIN assets ON assets.id = warranties.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_WARRANTY_SPEC: entity.Spec = (
    "code",
    ("asset", "asset_code"),
    ("site", "site_code"),
    "provider",
    "kind",
    "starts_on",
    "ends_on",
    "claim_limit_cents",
    "status",
)
warranty_row = entity.row_lookup(_WARRANTY_SELECT, "warranties", "warranty")


def add_warranty(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    provider: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    claim_limit_cents: int | None = None,
) -> Payload:
    code = validate.require_code(code)
    provider = validate.require_name(provider, "provider", max_len=120)
    kind = validate.require_choice(kind, WARRANTY_KINDS, "kind")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise ValidationError("ends_on must be after starts_on", code="bad_period")
    if claim_limit_cents is not None:
        require_positive(claim_limit_cents, "claim_limit")
    stamp = now_stamp()
    with store.transaction():
        asset = assets.get_asset_row(store, asset_code)
        entity.require_unique_code(store, "warranties", code, "warranty")
        store.execute(
            "INSERT INTO warranties(code, asset_id, provider, kind, starts_on,"
            " ends_on, claim_limit_cents, status, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                asset["id"],
                provider,
                kind,
                start.isoformat(),
                end.isoformat(),
                claim_limit_cents,
                stamp,
                stamp,
            ),
        )
        store.audit(actor, "warranty.add", "warranty", code, f"on {asset_code}")
        return entity.present(warranty_row(store, code), _WARRANTY_SPEC)


void_warranty = transitioner(
    "void_warranty",
    warranty_row,
    TransitionSpec(
        spec=_WARRANTY_SPEC,
        table="warranties",
        label="warranty",
        allowed_from=("active",),
        target="void",
        entity="warranty",
        audit_action="warranty.void",
    ),
)


def _committed_cents(store: Store, warranty_id: int) -> int:
    row = store.fetch_one(
        "SELECT COALESCE(SUM(approved_cents), 0) AS cents FROM warranty_claims"
        " WHERE warranty_id = ? AND status IN ('approved', 'settled')",
        (warranty_id,),
    )
    return int(row["cents"] or 0) if row else 0


def _present_warranty(store: Store, row: Row, as_of: date) -> Payload:
    result = entity.present(row, _WARRANTY_SPEC)
    committed = _committed_cents(store, int(row["id"]))
    limit = row["claim_limit_cents"]
    result["committed_cents"] = committed
    result["remaining_cents"] = int(limit) - committed if limit is not None else None
    result["in_force"] = row["status"] == "active" and parse_day(
        str(row["starts_on"])
    ) <= as_of < parse_day(str(row["ends_on"]))
    result["days_remaining"] = max(0, (parse_day(str(row["ends_on"])) - as_of).days)
    return result


def get_warranty(store: Store, code: str, *, as_of: str) -> Payload:
    return _present_warranty(store, warranty_row(store, code), parse_day(as_of, "as_of"))


def list_warranties(
    store: Store,
    *,
    as_of: str,
    asset_code: str | None = None,
    site_code: str | None = None,
) -> list[Payload]:
    day = parse_day(as_of, "as_of")
    asset_filter = validate.require_code(asset_code, "asset") if asset_code else None
    site_filter = validate.require_code(site_code, "site") if site_code else None
    rows = store.fetch_all(
        f"{_WARRANTY_SELECT} WHERE (? IS NULL OR assets.code = ?)"
        " AND (? IS NULL OR sites.code = ?) ORDER BY warranties.ends_on",
        (asset_filter, asset_filter, site_filter, site_filter),
    )
    return [_present_warranty(store, row, day) for row in rows]


def expiring_warranties(store: Store, *, as_of: str, within_days: int = 90) -> Payload:
    """Active cover ending in the window, unused limit stated."""
    if within_days < 0:
        raise ValidationError("within_days must not be negative", code="negative_value")
    day = parse_day(as_of, "as_of")
    limit_day = horizon_day(day, within_days)
    items = [
        presented
        for presented in list_warranties(store, as_of=as_of)
        if presented["status"] == "active"
        and day <= parse_day(str(presented["ends_on"])) <= limit_day
    ]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "count": len(items),
        "warranties": items,
    }
