"""Generation and storage assets: solar arrays, turbines, batteries, inverters."""

from __future__ import annotations

from solvara.errors import ConflictError, NotFoundError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day
from solvara.units import format_kw, format_kwh, require_non_negative, require_positive
from solvara.validate import require_choice, require_code, require_name

ASSET_KINDS = ("solar_array", "wind_turbine", "battery", "inverter")
ASSET_STATUSES = (
    "planned",
    "installed",
    "operating",
    "maintenance",
    "faulted",
    "curtailed",
    "decommissioned",
)

TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("installed", "decommissioned"),
    "installed": ("operating", "maintenance", "decommissioned"),
    "operating": ("maintenance", "faulted", "curtailed", "decommissioned"),
    "maintenance": ("operating", "installed", "decommissioned"),
    "faulted": ("maintenance", "decommissioned"),
    "curtailed": ("operating", "maintenance", "faulted"),
    "decommissioned": (),
}

# Which asset kinds make sense at each site kind. Hybrid accepts all;
# storage sites hold batteries and inverters only.
SITE_ASSET_KINDS: dict[str, tuple[str, ...]] = {
    "solar": ("solar_array", "battery", "inverter"),
    "wind": ("wind_turbine", "battery", "inverter"),
    "hybrid": ASSET_KINDS,
    "storage": ("battery", "inverter"),
}


def _present(row: Row) -> Payload:
    return {
        "code": row["code"],
        "site": row["site_code"],
        "kind": row["kind"],
        "name": row["name"],
        "status": row["status"],
        "rated_power_w": row["rated_power_w"],
        "rated_kw": format_kw(int(row["rated_power_w"])),
        "capacity_wh": row["capacity_wh"],
        "capacity_kwh": format_kwh(int(row["capacity_wh"])),
        "installed_on": row["installed_on"],
    }


_SELECT = (
    "SELECT assets.*, sites.code AS site_code FROM assets"
    " JOIN sites ON sites.id = assets.site_id"
)


def get_asset_row(store: Store, code: str) -> Row:
    row = store.fetch_one(f"{_SELECT} WHERE assets.code = ?", (require_code(code),))
    if row is None:
        raise NotFoundError(f"asset not found: {code}", code="asset_not_found")
    return row


def add_asset(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    name: str,
    rated_power_w: int,
    capacity_wh: int = 0,
    installed_on: str | None = None,
) -> Payload:
    code = require_code(code)
    kind = require_choice(kind, ASSET_KINDS, "kind")
    name = require_name(name)
    require_positive(rated_power_w, "rated_power")
    require_non_negative(capacity_wh, "capacity")
    if kind == "battery" and capacity_wh <= 0:
        raise ValidationError("a battery asset requires capacity", code="capacity_required")
    if kind != "battery" and capacity_wh > 0:
        raise ValidationError(
            f"capacity applies to batteries only, not {kind}", code="capacity_not_applicable"
        )
    installed = parse_day(installed_on, "installed_on").isoformat() if installed_on else None
    now = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code)
        if kind not in SITE_ASSET_KINDS[str(site["kind"])]:
            raise ConflictError(
                f"a {kind} does not belong at a {site['kind']} site",
                code="asset_site_mismatch",
            )
        if site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        if store.fetch_one("SELECT id FROM assets WHERE code = ?", (code,)) is not None:
            raise ConflictError(f"asset code already exists: {code}", code="duplicate_code")
        store.execute(
            "INSERT INTO assets(code, site_id, kind, name, status, rated_power_w,"
            " capacity_wh, installed_on, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, 'planned', ?, ?, ?, ?, ?)",
            (code, site["id"], kind, name, rated_power_w, capacity_wh, installed, now, now),
        )
        store.audit(actor, "asset.add", "asset", code, f"{kind} at {site_code}")
        return _present(get_asset_row(store, code))


def set_asset_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = require_choice(status, ASSET_STATUSES, "status")
    with store.transaction():
        row = get_asset_row(store, code)
        current = str(row["status"])
        if status == current:
            raise ConflictError(f"asset {code} is already {status}", code="already_in_status")
        if status not in TRANSITIONS[current]:
            raise ConflictError(
                f"asset {code} cannot move from {current} to {status}",
                code="bad_transition",
            )
        if status == "operating":
            permit = store.fetch_one(
                "SELECT code FROM permits WHERE asset_id = ? AND status = 'active'"
                if "permits" in store.table_names()
                else "SELECT NULL AS code WHERE 0",
                (row["id"],),
            )
            if permit is not None:
                raise ConflictError(
                    f"asset {code} has active safety permit {permit['code']}"
                    " and cannot return to operating",
                    code="permit_active",
                )
        store.execute(
            "UPDATE assets SET status = ?, updated_at = ? WHERE id = ?",
            (status, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "asset.status", "asset", str(row["code"]), f"{current}->{status}")
        return _present(get_asset_row(store, code))


def get_asset(store: Store, code: str) -> Payload:
    return _present(get_asset_row(store, code))


def list_assets(
    store: Store,
    *,
    site_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[Payload]:
    site_code = require_code(site_code) if site_code is not None else None
    kind = require_choice(kind, ASSET_KINDS, "kind") if kind is not None else None
    status = require_choice(status, ASSET_STATUSES, "status") if status is not None else None
    rows = store.fetch_all(
        _SELECT + " WHERE (? IS NULL OR sites.code = ?)"
        " AND (? IS NULL OR assets.kind = ?)"
        " AND (? IS NULL OR assets.status = ?)"
        " ORDER BY assets.code",
        (site_code, site_code, kind, kind, status, status),
    )
    return [_present(row) for row in rows]
