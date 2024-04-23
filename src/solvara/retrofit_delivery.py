"""Retrofit installations and incentive funding.

An installation is one contractor delivering one approved package
over a dated window. The contractor must be active with insurance
covering the start, and a package carries at most one live
installation, so delivery is never promised twice. Progress counts
measures finished and may never exceed the bundle; completion
needs every measure done and the actual cost recorded, and
verification is second-person — the same transaction completes the
package and marks its measures installed, so the three records can
never disagree.

An incentive is grant, rebate, tax-credit, loan or subsidy money
applied for against a building (and optionally its package).
Approval is a second-person decision capped at the amount applied
for, payment is capped at the amount approved: funding can shrink
at each step, never grow.
"""

from __future__ import annotations

from solvara import contractors, entity, errors, validate
from solvara.render import Payload
from solvara.retrofit_buildings import building_row
from solvara.retrofit_measures import package_row, package_totals
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, now_stamp, parse_day
from solvara.units import ratio_bp, require_non_negative

INSTALLATION_STATUSES = ("planned", "in_progress", "completed", "verified", "cancelled")
INSTALLATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": ("verified",),
    "verified": (),
    "cancelled": (),
}
INCENTIVE_KINDS = ("grant", "rebate", "tax_credit", "loan", "subsidy")
INCENTIVE_STATUSES = ("applied", "approved", "paid", "rejected", "expired")
INCENTIVE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "applied": ("approved", "rejected", "expired"),
    "approved": ("paid", "expired"),
    "paid": (),
    "rejected": (),
    "expired": (),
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


def record_progress(store: Store, actor: str, *, code: str, measures_completed: int) -> Payload:
    """Count measures finished; never beyond the bundle, never back."""
    require_non_negative(measures_completed, "measures_completed")
    with store.transaction():
        row = installation_row(store, code)
        if row["status"] != "in_progress":
            raise errors.ConflictError(
                f"installation {code} is {row['status']};" " progress needs work in progress",
                code="installation_not_in_progress",
            )
        total = int(package_totals(store, int(row["package_id"]))["measures"])
        if measures_completed > total:
            raise errors.ValidationError(
                f"measures_completed {measures_completed} exceeds the"
                f" {total} measures bundled in package {row['package_code']}",
                code="progress_exceeds_package",
            )
        if measures_completed < int(row["measures_completed"]):
            raise errors.ValidationError(
                f"measures_completed {measures_completed} goes backwards"
                f" from {row['measures_completed']}",
                code="progress_backwards",
            )
        store.execute(
            "UPDATE retrofit_installations SET measures_completed = ?,"
            " updated_at = ? WHERE id = ?",
            (measures_completed, now_stamp(), row["id"]),
        )
        store.audit(
            actor,
            "rbinstall.progress",
            "retrofit_installation",
            code,
            f"{measures_completed}/{total} measures",
        )
        return get_installation(store, code)


def _complete_package(store: Store, actor: str, row: Row, day: str) -> None:
    """Verified installation completes package and installs measures."""
    store.execute(
        "UPDATE retrofit_measures SET status = 'installed', updated_at = ?"
        " WHERE id IN (SELECT measure_id FROM retrofit_package_measures"
        "   WHERE package_id = ?) AND status = 'approved'",
        (now_stamp(), row["package_id"]),
    )
    package = package_row(store, str(row["package_code"]))
    entity.apply_status_change(
        store,
        actor,
        table="retrofit_packages",
        label="retrofit package",
        row=package,
        target="completed",
        transitions={
            "draft": (),
            "approved": ("completed",),
            "in_progress": ("completed",),
            "completed": (),
            "cancelled": (),
        },
        audit_action="rbpackage.status",
        entity="retrofit_package",
        extra={"completed_on": day},
    )


def set_installation_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    actual_cost_cents: int | None = None,
) -> Payload:
    """planned -> in_progress -> completed (all measures, actual cost)
    -> verified (second person; completes the package) / cancelled."""
    target = validate.require_choice(status, INSTALLATION_STATUSES, "status")
    day = day_or_today(on)
    if actual_cost_cents is not None:
        require_non_negative(actual_cost_cents, "actual_cost")
    with store.transaction():
        row = installation_row(store, code)
        entity.check_transition(
            "installation", code, str(row["status"]), target, INSTALLATION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "in_progress":
            package = package_row(store, str(row["package_code"]))
            if package["status"] == "approved":
                entity.apply_status_change(
                    store,
                    actor,
                    table="retrofit_packages",
                    label="retrofit package",
                    row=package,
                    target="in_progress",
                    transitions={"approved": ("in_progress",)},
                    audit_action="rbpackage.status",
                    entity="retrofit_package",
                )
        if target == "completed":
            total = int(package_totals(store, int(row["package_id"]))["measures"])
            if int(row["measures_completed"]) < total:
                raise errors.ConflictError(
                    f"installation {code} has finished"
                    f" {row['measures_completed']} of {total} measures",
                    code="installation_incomplete",
                )
            if actual_cost_cents is None:
                raise errors.ValidationError(
                    "completing an installation requires --actual-cost-usd",
                    code="actual_cost_required",
                )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"completed_on {day} precedes starts_on {row['starts_on']}",
                    code="completed_before_start",
                )
            extra = {"completed_on": day, "actual_cost_cents": actual_cost_cents}
        if target == "verified":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"installation {code} was recorded by {actor};" " a second person must verify it",
            )
            if day < str(row["completed_on"]):
                raise errors.ValidationError(
                    f"verified_on {day} precedes completed_on" f" {row['completed_on']}",
                    code="verified_before_completed",
                )
            extra = {"verified_by": actor, "verified_on": day}
        if target == "cancelled" and row["package_status"] == "in_progress":
            package = package_row(store, str(row["package_code"]))
            entity.apply_status_change(
                store,
                actor,
                table="retrofit_packages",
                label="retrofit package",
                row=package,
                target="approved",
                transitions={"in_progress": ("approved",)},
                audit_action="rbpackage.status",
                entity="retrofit_package",
            )
        entity.apply_status_change(
            store,
            actor,
            table="retrofit_installations",
            label="installation",
            row=row,
            target=target,
            transitions=INSTALLATION_TRANSITIONS,
            audit_action="rbinstall.status",
            entity="retrofit_installation",
            extra=extra,
        )
        if target == "verified":
            _complete_package(store, actor, row, day)
        return get_installation(store, code)


_INCENTIVE_SELECT = (
    "SELECT retrofit_incentives.*, retrofit_buildings.code AS building_code,"
    " retrofit_packages.code AS package_code FROM retrofit_incentives"
    " JOIN retrofit_buildings"
    "   ON retrofit_buildings.id = retrofit_incentives.building_id"
    " LEFT JOIN retrofit_packages"
    "   ON retrofit_packages.id = retrofit_incentives.package_id"
)
_INCENTIVE_SPEC: entity.Spec = (
    "code",
    ("building", "building_code"),
    ("package", "package_code"),
    "programme",
    "kind",
    "applied_cents",
    entity.cents_field("applied_usd", "applied_cents"),
    "approved_cents",
    entity.cents_field("approved_usd", "approved_cents", optional=True),
    "paid_cents",
    entity.cents_field("paid_usd", "paid_cents", optional=True),
    "status",
    "applied_on",
    "decided_by",
    "decided_on",
    "paid_on",
    "created_by",
    *entity.SPEC_TAIL,
)
incentive_row = entity.row_lookup(_INCENTIVE_SELECT, "retrofit_incentives", "incentive")


def present_incentive(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _INCENTIVE_SPEC)
    presented["funding_bp_of_applied"] = ratio_bp(
        int(row["paid_cents"]) if row["paid_cents"] is not None else 0,
        int(row["applied_cents"]),
    )
    presented["is_open"] = row["status"] in ("applied", "approved")
    return presented


get_incentive = entity.derived_presenter(incentive_row, present_incentive)
list_incentives = entity.presenting_lister(
    "list_incentives",
    _INCENTIVE_SELECT,
    _INCENTIVE_SPEC,
    "retrofit_incentives.applied_on, retrofit_incentives.code",
    (
        ("building_code", "retrofit_buildings.code", validate.optional_code),
        (
            "status",
            "retrofit_incentives.status",
            validate.choice_filter(INCENTIVE_STATUSES, "status"),
        ),
        ("kind", "retrofit_incentives.kind", validate.choice_filter(INCENTIVE_KINDS, "kind")),
    ),
    get_incentive,
)


def add_incentive(
    store: Store,
    actor: str,
    *,
    code: str,
    building_code: str,
    package_code: str | None = None,
    programme: str,
    kind: str,
    applied_cents: int,
    applied_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    programme = validate.require_name(programme, "programme")
    kind = validate.require_choice(kind, INCENTIVE_KINDS, "kind")
    if applied_cents <= 0:
        raise errors.ValidationError("applied amount must be positive", code="non_positive_value")
    day = parse_day(applied_on, "applied_on").isoformat()
    note = validate.optional_text(note, "note")
    with store.transaction():
        building = building_row(store, building_code)
        if building["status"] == "retired":
            raise errors.ConflictError(
                f"building {building_code} is retired", code="building_retired"
            )
        package_id: int | None = None
        if package_code is not None:
            package = package_row(store, package_code)
            if int(package["building_id"]) != int(building["id"]):
                raise errors.ValidationError(
                    f"package {package_code} belongs to building"
                    f" {package['building_code']}, not {building_code}",
                    code="package_building_mismatch",
                )
            package_id = int(package["id"])
        return entity.create_row(
            store,
            actor,
            table="retrofit_incentives",
            label="incentive",
            values={
                "code": code,
                "building_id": building["id"],
                "package_id": package_id,
                "programme": programme,
                "kind": kind,
                "applied_cents": applied_cents,
                "approved_cents": None,
                "paid_cents": None,
                "status": "applied",
                "applied_on": day,
                "decided_by": None,
                "decided_on": None,
                "paid_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="rbincentive.add",
            entity="retrofit_incentive",
            detail=f"{kind} {programme} for {building_code}",
            present_row=lambda s, c: get_incentive(s, c),
        )


def set_incentive_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    approved_cents: int | None = None,
    paid_cents: int | None = None,
) -> Payload:
    """applied -> approved (second person, capped) / rejected / expired;
    approved -> paid (capped at approved) / expired."""
    target = validate.require_choice(status, INCENTIVE_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = incentive_row(store, code)
        entity.check_transition(
            "incentive", code, str(row["status"]), target, INCENTIVE_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target in ("approved", "rejected"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"incentive {code} was applied for by {actor};" " a second person must decide it",
            )
            if day < str(row["applied_on"]):
                raise errors.ValidationError(
                    f"decided_on {day} precedes applied_on {row['applied_on']}",
                    code="decided_before_applied",
                )
            extra = {"decided_by": actor, "decided_on": day}
        if target == "approved":
            if approved_cents is None:
                raise errors.ValidationError(
                    "approving an incentive requires --approved-usd",
                    code="approved_amount_required",
                )
            require_non_negative(approved_cents, "approved")
            if approved_cents > int(row["applied_cents"]):
                raise errors.ValidationError(
                    f"approved {approved_cents} cents exceeds applied"
                    f" {row['applied_cents']} cents",
                    code="approved_exceeds_applied",
                )
            extra["approved_cents"] = approved_cents
        if target == "paid":
            if paid_cents is None:
                raise errors.ValidationError(
                    "paying an incentive requires --paid-usd",
                    code="paid_amount_required",
                )
            require_non_negative(paid_cents, "paid")
            if paid_cents > int(row["approved_cents"]):
                raise errors.ValidationError(
                    f"paid {paid_cents} cents exceeds approved" f" {row['approved_cents']} cents",
                    code="paid_exceeds_approved",
                )
            if day < str(row["decided_on"]):
                raise errors.ValidationError(
                    f"paid_on {day} precedes decided_on {row['decided_on']}",
                    code="paid_before_decided",
                )
            extra = {"paid_cents": paid_cents, "paid_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="retrofit_incentives",
            label="incentive",
            row=row,
            target=target,
            transitions=INCENTIVE_TRANSITIONS,
            audit_action="rbincentive.status",
            entity="retrofit_incentive",
            extra=extra,
        )
        return get_incentive(store, code)


__all__ = [
    "INCENTIVE_KINDS",
    "INCENTIVE_STATUSES",
    "INSTALLATION_STATUSES",
    "add_incentive",
    "add_installation",
    "get_incentive",
    "get_installation",
    "incentive_row",
    "installation_row",
    "list_incentives",
    "list_installations",
    "record_progress",
    "set_incentive_status",
    "set_installation_status",
]
