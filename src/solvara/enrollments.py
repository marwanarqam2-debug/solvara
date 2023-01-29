"""Service enrollments: site capacity committed to an ancillary product.

An enrollment is a draft until activated. Capacity may not exceed
the site's operating rated power, the product must be active, and no
other live enrollment for the same site and product may overlap the
window; activation re-checks all three because plant, product and
neighbouring enrollments may have moved since drafting.
"""

from __future__ import annotations

from solvara import entity, market, validate
from solvara.ancillary import product_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_bp, format_kw, format_price_micro, require_bp, require_positive

ENROLLMENT_STATUSES = ("draft", "active", "suspended", "expired", "terminated")
_LIVE = ("draft", "active", "suspended")

_ENROLLMENT_SELECT = (
    "SELECT service_enrollments.*, sites.code AS site_code,"
    " ancillary_products.code AS product_code,"
    " ancillary_products.kind AS product_kind,"
    " ancillary_products.region AS region"
    " FROM service_enrollments"
    " JOIN sites ON sites.id = service_enrollments.site_id"
    " JOIN ancillary_products ON ancillary_products.id = service_enrollments.product_id"
)
_ENROLLMENT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("product", "product_code"),
    "product_kind",
    "region",
    "capacity_w",
    ("capacity_kw", lambda r: format_kw(int(r["capacity_w"]))),
    "availability_price_micro_cents_per_kw_h",
    (
        "availability_usd_per_kw_h",
        lambda r: format_price_micro(int(r["availability_price_micro_cents_per_kw_h"])),
    ),
    "utilisation_price_micro_cents_per_kw_h",
    (
        "utilisation_usd_per_kw_h",
        lambda r: format_price_micro(int(r["utilisation_price_micro_cents_per_kw_h"])),
    ),
    "penalty_bp",
    ("penalty_percent", lambda r: format_bp(int(r["penalty_bp"]))),
    "starts_on",
    "ends_on",
    "status",
    "created_by",
    "note",
)
enrollment_row = entity.row_lookup(_ENROLLMENT_SELECT, "service_enrollments", "service enrollment")
get_enrollment = entity.presenter(enrollment_row, _ENROLLMENT_SPEC)

list_enrollments = entity.lister(
    "list_enrollments",
    _ENROLLMENT_SELECT,
    _ENROLLMENT_SPEC,
    "service_enrollments.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("product_code", "ancillary_products.code", validate.optional_code),
        (
            "status",
            "service_enrollments.status",
            validate.choice_filter(ENROLLMENT_STATUSES, "status"),
        ),
    ),
)


def operating_rated_w(store: Store, site_id: object) -> int:
    """Rated watts of a site's operating assets: the enrollable ceiling."""
    row = store.fetch_one(
        "SELECT COALESCE(SUM(rated_power_w), 0) AS watts FROM assets"
        " WHERE site_id = ? AND status = 'operating'",
        (site_id,),
    )
    return int(row["watts"]) if row is not None else 0


def _require_capacity(store: Store, site: Row, capacity_w: int) -> None:
    ceiling = operating_rated_w(store, site["id"])
    if capacity_w > ceiling:
        raise ConflictError(
            f"capacity {capacity_w} W exceeds operating rated {ceiling} W" f" at {site['code']}",
            code="capacity_over_rated",
        )


def _require_no_overlap(
    store: Store, site_id: object, product_id: object, starts_on: str, ends_on: str
) -> None:
    """One live enrollment per site and product at a time."""
    overlap = store.fetch_one(
        "SELECT code FROM service_enrollments WHERE site_id = ? AND product_id = ?"
        " AND status IN ('draft', 'active', 'suspended')"
        " AND starts_on < ? AND ? < ends_on LIMIT 1",
        (site_id, product_id, ends_on, starts_on),
    )
    if overlap is not None:
        raise ConflictError(
            f"enrollment overlaps {overlap['code']} for the same site and product",
            code="enrollment_overlap",
        )


def _require_service_price(value: int, field: str) -> int:
    if value < 0:
        raise ValidationError(f"{field} must not be negative", code="negative_value")
    return market.require_price_micro(value, field)


def add_enrollment(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    product_code: str,
    capacity_w: int,
    availability_price_micro_cents_per_kw_h: int,
    utilisation_price_micro_cents_per_kw_h: int,
    penalty_bp: int = 0,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    """Enrol site capacity in a product as a draft for a date window.

    Capacity may not exceed the site's operating rated power, the
    product must be active, and no other live enrollment for the same
    site and product may overlap the window (touching windows may).
    """
    code = validate.require_code(code)
    require_positive(capacity_w, "capacity")
    availability = _require_service_price(
        availability_price_micro_cents_per_kw_h, "availability_price"
    )
    utilisation = _require_service_price(
        utilisation_price_micro_cents_per_kw_h, "utilisation_price"
    )
    penalty_bp = require_bp(penalty_bp, "penalty")
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    if end <= start:
        raise ValidationError("enrollment end must be after start", code="bad_period")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = require_open_site(store, site_code)
        product = product_row(store, product_code)
        if product["status"] != "active":
            raise ConflictError(
                f"ancillary product {product_code} is retired", code="product_retired"
            )
        _require_capacity(store, site, capacity_w)
        _require_no_overlap(store, site["id"], product["id"], start.isoformat(), end.isoformat())
        return entity.create_row(
            store,
            actor,
            table="service_enrollments",
            label="service enrollment",
            values={
                "code": code,
                "site_id": site["id"],
                "product_id": product["id"],
                "capacity_w": capacity_w,
                "availability_price_micro_cents_per_kw_h": availability,
                "utilisation_price_micro_cents_per_kw_h": utilisation,
                "penalty_bp": penalty_bp,
                "starts_on": start.isoformat(),
                "ends_on": end.isoformat(),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="enrollment.add",
            entity="service_enrollment",
            detail=f"{site_code} {product_code} capacity_w={capacity_w}",
            lookup=enrollment_row,
            spec=_ENROLLMENT_SPEC,
        )


def _activation_check(store: Store, row: Row) -> None:
    """Activation re-checks what may have moved since drafting."""
    product = store.fetch_one(
        "SELECT status FROM ancillary_products WHERE id = ?", (row["product_id"],)
    )
    if product is None or product["status"] != "active":
        raise ConflictError(
            f"ancillary product {row['product_code']} is retired", code="product_retired"
        )
    site = store.fetch_one("SELECT * FROM sites WHERE id = ?", (row["site_id"],))
    if site is not None:
        _require_capacity(store, site, int(row["capacity_w"]))
    overlap = entity.overlapping_code(
        store,
        "service_enrollments",
        equals={"site_id": row["site_id"], "product_id": row["product_id"]},
        statuses=("active", "suspended"),
        row=row,
    )
    if overlap is not None:
        raise ConflictError(
            f"enrollment overlaps {overlap} for the same site and product",
            code="enrollment_overlap",
        )


def set_enrollment_status(store: Store, actor: str, code: str, status: str) -> Payload:
    """Move an enrollment through the draft lifecycle.

    Activation re-checks product, capacity and overlap; termination
    refuses while instructed or unverified events are outstanding;
    expiry refuses before the enrollment window has ended.
    """
    target = validate.require_choice(status, ENROLLMENT_STATUSES, "status")
    guard = entity.activation_guard(
        store,
        target=target,
        overlap_check=_activation_check,
        blocker_sql=(
            "SELECT code FROM service_events WHERE enrollment_id = ?"
            " AND status != 'verified' LIMIT 1"
        ),
        blocker_message="enrollment {code} has unverified service event {blocker}",
        blocker_code="events_outstanding",
    )
    return entity.lifecycle_status(
        store,
        actor,
        table="service_enrollments",
        label="service enrollment",
        target=target,
        transitions=entity.DRAFT_LIFECYCLE,
        audit_action="enrollment.status",
        entity="service_enrollment",
        guard=guard,
        expires_on=lambda r: str(r["ends_on"]),
        lookup=enrollment_row,
        code=code,
        spec=_ENROLLMENT_SPEC,
    )
