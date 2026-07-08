"""Generation sites: lifecycle state machine and capacity rollups."""

from __future__ import annotations

from solvara.entity import create_row, row_lookup
from solvara.entity_decisions import lifecycle_status
from solvara.entity_present import Spec, kw_field, presenter, row_presenter
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import require_non_negative
from solvara.validate import escape_like, optional_text, require_choice, require_code, require_name

SITE_KINDS = ("solar", "wind", "hybrid", "storage")
SITE_STATUSES = ("planned", "commissioning", "operating", "suspended", "decommissioned")

# Decommissioned is terminal; suspended sites may return to operating.
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("commissioning", "decommissioned"),
    "commissioning": ("operating", "suspended", "decommissioned"),
    "operating": ("suspended", "decommissioned"),
    "suspended": ("operating", "decommissioned"),
    "decommissioned": (),
}


_SPEC: Spec = (
    "code",
    "name",
    "kind",
    "status",
    "grid_limit_w",
    kw_field("grid_limit_kw", "grid_limit_w"),
    "timezone",
    "commissioned_on",
    "created_at",
    "updated_at",
)


_present = row_presenter(_SPEC)
get_site_row = row_lookup("SELECT * FROM sites", "sites", "site")


def require_site_filter(store: Store, site_code: str | None) -> None:
    """Validate an optional report site filter; None means all sites.

    The one existence check behind every report's ``--site`` filter,
    instead of each report module restating the None guard around
    ``get_site_row`` (or wrapping it in a private helper).
    """
    if site_code is not None:
        get_site_row(store, site_code)


def check_site_filter(store: Store, site_code: str | None) -> Row | None:
    """Validate an optional report site filter; None means all sites.

    The one optional-site check behind the report modules, instead of
    each restating ``if site_code is not None: get_site_row(...)``
    (land_reports even carried its own private copy). Returns the
    site row when a filter was given, so callers that need the id or
    status do not look it up twice.
    """
    return get_site_row(store, site_code) if site_code is not None else None


def site_filter_params(store: Store, site_code: str | None) -> list[object]:
    """Validated optional site filter as doubled SQL parameters.

    Report queries bind the site filter twice for the
    ``(? IS NULL OR sites.code = ?)`` idiom; this is the one place
    that validates the filter and builds that pair, instead of a
    private copy per report module.
    """
    check_site_filter(store, site_code)
    return [site_code, site_code]


def check_site_open(status: object, code: object) -> None:
    """Refuse a decommissioned site, the ``site_closed`` conflict.

    The one guard behind every register that activates or takes
    new obligations on a site: callers pass the site status/code
    their row already carries (joined ``site_status``/``site_code``
    or a fetched site row) instead of restating the check and its
    message in each guard.
    """
    if status == "decommissioned":
        raise ConflictError(f"site {code} is decommissioned", code="site_closed")


def require_open_site(store: Store, code: str) -> Row:
    """Site row for new obligations; decommissioned sites take none."""
    site = get_site_row(store, code)
    check_site_open(site["status"], code)
    return site


def add_site(
    store: Store,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    grid_limit_w: int,
    timezone: str = "UTC",
    commissioned_on: str | None = None,
) -> Payload:
    code = require_code(code)
    name = require_name(name)
    kind = require_choice(kind, SITE_KINDS, "kind")
    require_non_negative(grid_limit_w, "grid_limit")
    tz = optional_text(timezone, "timezone", max_len=64) or "UTC"
    commissioned = optional_day(commissioned_on, "commissioned_on")
    with store.transaction():
        return create_row(
            store,
            actor,
            table="sites",
            label="site",
            values={
                "code": code,
                "name": name,
                "kind": kind,
                "status": "planned",
                "grid_limit_w": grid_limit_w,
                "timezone": tz,
                "commissioned_on": commissioned,
            },
            audit_action="site.add",
            entity="site",
            detail=f"{kind} grid_limit_w={grid_limit_w}",
            lookup=get_site_row,
            spec=_SPEC,
        )


def set_site_status(store: Store, actor: str, code: str, status: str) -> Payload:
    status = require_choice(status, SITE_STATUSES, "status")

    def guard(row: Row) -> None:
        if status == "operating":
            _require_operating_assets(store, int(row["id"]), code)
        if status == "decommissioned":
            _require_all_assets_decommissioned(store, int(row["id"]), code)

    return lifecycle_status(
        store,
        actor,
        table="sites",
        label="site",
        target=status,
        transitions=TRANSITIONS,
        audit_action="site.status",
        entity="site",
        guard=guard,
        lookup=get_site_row,
        code=code,
        spec=_SPEC,
    )


def _require_operating_assets(store: Store, site_id: int, code: str) -> None:
    row = store.fetch_one(
        "SELECT COUNT(*) AS n FROM assets WHERE site_id = ? AND status = 'operating'",
        (site_id,),
    )
    if row is None or int(row["n"]) == 0:
        raise ConflictError(
            f"site {code} has no operating assets and cannot enter operating status",
            code="no_operating_assets",
        )


def _require_all_assets_decommissioned(store: Store, site_id: int, code: str) -> None:
    row = store.fetch_one(
        "SELECT code FROM assets WHERE site_id = ? AND status != 'decommissioned'"
        " ORDER BY code LIMIT 1",
        (site_id,),
    )
    if row is not None:
        raise ConflictError(
            f"site {code} still has asset {row['code']} not decommissioned",
            code="assets_not_decommissioned",
        )


get_site = presenter(get_site_row, _SPEC)


def list_sites(
    store: Store, *, status: str | None = None, kind: str | None = None, search: str = ""
) -> list[Payload]:
    status = require_choice(status, SITE_STATUSES, "status") if status is not None else None
    kind = require_choice(kind, SITE_KINDS, "kind") if kind is not None else None
    pattern = f"%{escape_like(search)}%" if search else None
    rows = store.fetch_all(
        "SELECT * FROM sites"
        " WHERE (? IS NULL OR status = ?)"
        " AND (? IS NULL OR kind = ?)"
        " AND (? IS NULL OR code LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\')"
        " ORDER BY code",
        (status, status, kind, kind, pattern, pattern, pattern),
    )
    return [_present(row) for row in rows]


def site_capacity(store: Store, code: str) -> Payload:
    """Rated capacity by asset kind/status against the grid export limit."""
    site = get_site_row(store, code)
    rows = store.fetch_all(
        "SELECT kind, status, COUNT(*) AS n, SUM(rated_power_w) AS watts,"
        " SUM(capacity_wh) AS wh FROM assets WHERE site_id = ?"
        " GROUP BY kind, status ORDER BY kind, status",
        (site["id"],),
    )
    breakdown = [
        {
            "kind": row["kind"],
            "status": row["status"],
            "assets": int(row["n"]),
            "rated_w": int(row["watts"] or 0),
            "capacity_wh": int(row["wh"] or 0),
        }
        for row in rows
    ]
    operating_w = sum(b["rated_w"] for b in breakdown if b["status"] == "operating")
    installed_w = sum(
        b["rated_w"] for b in breakdown if b["status"] not in ("planned", "decommissioned")
    )
    grid_limit_w = int(site["grid_limit_w"])
    if grid_limit_w < 0:  # pragma: no cover - schema CHECK prevents this
        raise ValidationError("grid limit is negative", code="negative_value")
    return {
        "site": site["code"],
        "status": site["status"],
        "grid_limit_w": grid_limit_w,
        "operating_rated_w": operating_w,
        "installed_rated_w": installed_w,
        "over_grid_limit": grid_limit_w > 0 and operating_w > grid_limit_w,
        "breakdown": breakdown,
    }
