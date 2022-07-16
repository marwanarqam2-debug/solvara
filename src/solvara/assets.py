"""Generation and storage assets: solar arrays, turbines, batteries, inverters."""

from __future__ import annotations

from solvara.entity import (
    Spec,
    apply_status_change,
    lister,
    present,
    require_row,
    require_unique_code,
)
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day
from solvara.units import format_kw, format_kwh, require_non_negative, require_positive
from solvara.validate import (
    choice_filter,
    optional_code,
    require_choice,
    require_code,
    require_name,
)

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


_SPEC: Spec = (
    "code",
    ("site", "site_code"),
    "kind",
    "name",
    "status",
    "rated_power_w",
    ("rated_kw", lambda r: format_kw(int(r["rated_power_w"]))),
    "capacity_wh",
    ("capacity_kwh", lambda r: format_kwh(int(r["capacity_wh"]))),
    "installed_on",
)


def _present(row: Row) -> Payload:
    return present(row, _SPEC)


_SELECT = (
    "SELECT assets.*, sites.code AS site_code FROM assets"
    " JOIN sites ON sites.id = assets.site_id"
)


def get_asset_row(store: Store, code: str) -> Row:
    row = store.fetch_one(f"{_SELECT} WHERE assets.code = ?", (require_code(code),))
    return require_row(row, "asset", code)


def resolve_site_asset(
    store: Store, site_code: str, asset_code: str | None
) -> tuple[Row, int | None]:
    """Site row plus optional asset id, refusing a foreign asset.

    Shared by every domain that scopes a record to a site with an
    optional asset inside it (incidents, alarm rules), so the
    mismatch error is identical wherever it surfaces.
    """
    site = get_site_row(store, site_code)
    if asset_code is None:
        return site, None
    asset = get_asset_row(store, asset_code)
    if int(asset["site_id"]) != int(site["id"]):
        raise ValidationError(
            f"asset {asset_code} is not at site {site_code}",
            code="asset_site_mismatch",
        )
    return site, int(asset["id"])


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
        require_unique_code(store, "assets", code, "asset")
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

        def guard() -> None:
            if status == "operating":
                permit = store.fetch_one(
                    "SELECT code FROM permits WHERE asset_id = ? AND status = 'active'",
                    (row["id"],),
                )
                if permit is not None:
                    raise ConflictError(
                        f"asset {code} has active safety permit {permit['code']}"
                        " and cannot return to operating",
                        code="permit_active",
                    )

        apply_status_change(
            store,
            actor,
            table="assets",
            label="asset",
            row=row,
            target=status,
            transitions=TRANSITIONS,
            audit_action="asset.status",
            entity="asset",
            guard=guard,
        )
        return _present(get_asset_row(store, code))


def get_asset(store: Store, code: str) -> Payload:
    return _present(get_asset_row(store, code))


list_assets = lister(
    "list_assets",
    _SELECT,
    _SPEC,
    "assets.code",
    (
        ("site_code", "sites.code", optional_code),
        ("kind", "assets.kind", choice_filter(ASSET_KINDS, "kind")),
        ("status", "assets.status", choice_filter(ASSET_STATUSES, "status")),
    ),
)
