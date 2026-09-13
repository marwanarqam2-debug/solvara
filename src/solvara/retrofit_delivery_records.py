"""Retrofit installations.

Split from ``retrofit_delivery`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``retrofit_delivery``, which
import surface.
"""

from __future__ import annotations

from solvara import contractors, entity, errors, validate
from solvara.render import Payload
from solvara.retrofit_packages import package_row, package_totals
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp

INSTALLATION_STATUSES = ("planned", "in_progress", "completed", "verified", "cancelled")
INSTALLATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": ("verified",),
    "verified": (),
    "cancelled": (),
}

_INSTALL_SELECT = (
    "SELECT retrofit_installations.*, retrofit_packages.code AS package_code,"
    " retrofit_packages.status AS package_status,"
    " retrofit_buildings.code AS building_code,"
    " contractors.code AS contractor_code FROM retrofit_installations"
    " JOIN retrofit_packages"
    "   ON retrofit_packages.id = retrofit_installations.package_id"
    " JOIN retrofit_buildings"
    "   ON retrofit_buildings.id = retrofit_packages.building_id"
    " JOIN contractors ON contractors.id = retrofit_installations.contractor_id"
)
_INSTALL_SPEC: entity.Spec = (
    "code",
    ("package", "package_code"),
    ("building", "building_code"),
    ("contractor", "contractor_code"),
    "status",
    "starts_on",
    "ends_on",
    "measures_completed",
    "actual_cost_cents",
    entity.cents_field("actual_cost_usd", "actual_cost_cents", optional=True),
    "completed_on",
    "verified_by",
    "verified_on",
    "created_by",
    *entity.SPEC_TAIL,
)
installation_row = entity.row_lookup(_INSTALL_SELECT, "retrofit_installations", "installation")


def present_installation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _INSTALL_SPEC)
    totals = package_totals(store, int(row["package_id"]))
    presented["measures_total"] = int(totals["measures"])
    presented["est_cost_cents"] = int(totals["est_cost_cents"])
    presented["progress_bp"] = ratio_bp(int(row["measures_completed"]), presented["measures_total"])
    actual = row["actual_cost_cents"]
    presented["cost_variance_cents"] = (
        int(actual) - presented["est_cost_cents"] if actual is not None else None
    )
    presented["over_estimate"] = bool(
        presented["cost_variance_cents"] is not None and presented["cost_variance_cents"] > 0
    )
    return presented


get_installation = entity.derived_presenter(installation_row, present_installation)
list_installations = entity.presenting_lister(
    "list_installations",
    _INSTALL_SELECT,
    _INSTALL_SPEC,
    "retrofit_installations.starts_on, retrofit_installations.code",
    (
        ("package_code", "retrofit_packages.code", validate.optional_code),
        ("contractor_code", "contractors.code", validate.optional_code),
        (
            "status",
            "retrofit_installations.status",
            validate.choice_filter(INSTALLATION_STATUSES, "status"),
        ),
    ),
    get_installation,
)


def _require_contractor(store: Store, code: str, starts_on: str) -> Row:
    contractor = contractors.contractor_row(store, code)
    if contractor["status"] != "active":
        raise errors.ConflictError(
            f"contractor {code} is {contractor['status']};"
            " retrofit work needs an active contractor",
            code="contractor_not_active",
        )
    expiry = contractor["insurance_expiry_on"]
    if expiry is not None and str(expiry) < starts_on:
        raise errors.ConflictError(
            f"contractor {code} insurance expired {expiry} before" f" work starts {starts_on}",
            code="contractor_insurance_expired",
        )
    return contractor


def add_installation(
    store: Store,
    actor: str,
    *,
    code: str,
    package_code: str,
    contractor_code: str,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    starts = parse_day(starts_on, "starts_on").isoformat()
    ends = parse_day(ends_on, "ends_on").isoformat()
    if ends < starts:
        raise errors.ValidationError(
            f"ends_on {ends} precedes starts_on {starts}",
            code="window_inverted",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        package = package_row(store, package_code)
        if package["status"] not in ("approved", "in_progress"):
            raise errors.ConflictError(
                f"package {package_code} is {package['status']};"
                " installations need an approved package",
                code="package_not_approved",
            )
        live = store.fetch_one(
            "SELECT code FROM retrofit_installations WHERE package_id = ?"
            " AND status IN ('planned','in_progress') LIMIT 1",
            (package["id"],),
        )
        if live is not None:
            raise errors.ConflictError(
                f"package {package_code} already has live installation" f" {live['code']}",
                code="installation_already_live",
            )
        contractor = _require_contractor(store, contractor_code, starts)
        return entity.create_row(
            store,
            actor,
            table="retrofit_installations",
            label="installation",
            values={
                "code": code,
                "package_id": package["id"],
                "contractor_id": contractor["id"],
                "status": "planned",
                "starts_on": starts,
                "ends_on": ends,
                "measures_completed": 0,
                "actual_cost_cents": None,
                "completed_on": None,
                "verified_by": None,
                "verified_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="rbinstall.add",
            entity="retrofit_installation",
            detail=f"{contractor_code} installs {package_code}",
            present_row=lambda s, c: get_installation(s, c),
        )
