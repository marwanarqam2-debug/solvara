"""Retrofit installations.

An installation is one contractor delivering one approved package
over a dated window. The contractor must be active with insurance
covering the start, and a package carries at most one live
installation, so delivery is never promised twice. Progress counts
measures finished and may never exceed the bundle; completion
needs every measure done and the actual cost recorded, and
verification is second-person — the same transaction completes the
package and marks its measures installed, so the three records can
never disagree.

Incentive funding lives in retrofit_incentives.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.retrofit_packages import package_row, package_totals
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, now_stamp
from solvara.units import require_non_negative

from solvara.retrofit_delivery_records import (
    INSTALLATION_STATUSES as INSTALLATION_STATUSES,
    INSTALLATION_TRANSITIONS as INSTALLATION_TRANSITIONS,
    _INSTALL_SELECT as _INSTALL_SELECT,
    _INSTALL_SPEC as _INSTALL_SPEC,
    installation_row as installation_row,
    present_installation as present_installation,
    get_installation as get_installation,
    list_installations as list_installations,
    _require_contractor as _require_contractor,
    add_installation as add_installation,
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
