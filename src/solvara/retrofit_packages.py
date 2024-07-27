"""Retrofit packages bundling approved measures.

Split from retrofit_measures at the package seam; the measure
register stays there and re-exports this module. A package bundles
approved measures for one building in sequence against a budget
and a target saving share. Measures join or leave only while the
package is draft; approval is second-person and refused when the
bundled estimates exceed the budget or fall short of the target,
so an approved package is a promise the numbers already support.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.retrofit_buildings import require_live_building
from solvara.retrofit_measures import measure_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, now_stamp
from solvara.units import ratio_bp, require_bp, require_non_negative, require_positive

PACKAGE_STATUSES = ("draft", "approved", "in_progress", "completed", "cancelled")
PACKAGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}


_PACKAGE_SELECT = (
    "SELECT retrofit_packages.*, retrofit_buildings.code AS building_code,"
    " retrofit_buildings.baseline_energy_wh AS building_baseline_wh"
    " FROM retrofit_packages"
    " JOIN retrofit_buildings"
    "   ON retrofit_buildings.id = retrofit_packages.building_id"
)
_PACKAGE_SPEC: entity.Spec = (
    "code",
    ("building", "building_code"),
    "name",
    "target_saving_bp",
    entity.bp_field("target_saving_percent", "target_saving_bp"),
    "budget_cents",
    entity.cents_field("budget_usd", "budget_cents"),
    "status",
    "approved_by",
    "approved_on",
    "completed_on",
    "created_by",
    *entity.SPEC_TAIL,
)
package_row = entity.row_lookup(_PACKAGE_SELECT, "retrofit_packages", "retrofit package")


def package_totals(store: Store, package_id: int) -> Row:
    """Bundled measure count, estimated cost and annual saving."""
    return entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS measures,"
            " COALESCE(SUM(retrofit_measures.est_cost_cents), 0) AS est_cost_cents,"
            " COALESCE(SUM(retrofit_measures.est_annual_saving_wh), 0)"
            "   AS est_annual_saving_wh"
            " FROM retrofit_package_measures"
            " JOIN retrofit_measures"
            "   ON retrofit_measures.id = retrofit_package_measures.measure_id"
            " WHERE retrofit_package_measures.package_id = ?",
            (package_id,),
        )
    )


def present_package(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PACKAGE_SPEC)
    totals = package_totals(store, int(row["id"]))
    presented["measures"] = int(totals["measures"])
    presented["est_cost_cents"] = int(totals["est_cost_cents"])
    presented["est_annual_saving_wh"] = int(totals["est_annual_saving_wh"])
    presented["est_saving_bp"] = ratio_bp(
        presented["est_annual_saving_wh"], int(row["building_baseline_wh"])
    )
    presented["budget_headroom_cents"] = int(row["budget_cents"]) - presented["est_cost_cents"]
    presented["over_budget"] = presented["budget_headroom_cents"] < 0
    presented["meets_target"] = bool(
        presented["est_saving_bp"] is not None
        and presented["est_saving_bp"] >= int(row["target_saving_bp"])
    )
    lines = store.fetch_all(
        "SELECT retrofit_measures.code AS measure,"
        " retrofit_measures.kind AS kind,"
        " retrofit_measures.status AS measure_status,"
        " retrofit_package_measures.sequence AS sequence"
        " FROM retrofit_package_measures"
        " JOIN retrofit_measures"
        "   ON retrofit_measures.id = retrofit_package_measures.measure_id"
        " WHERE retrofit_package_measures.package_id = ?"
        " ORDER BY retrofit_package_measures.sequence",
        (row["id"],),
    )
    presented["measure_lines"] = [dict(line) for line in lines]
    return presented


get_package = entity.derived_presenter(package_row, present_package)
list_packages = entity.presenting_lister(
    "list_packages",
    _PACKAGE_SELECT,
    _PACKAGE_SPEC,
    "retrofit_packages.code",
    (
        ("building_code", "retrofit_buildings.code", validate.optional_code),
        (
            "status",
            "retrofit_packages.status",
            validate.choice_filter(PACKAGE_STATUSES, "status"),
        ),
    ),
    get_package,
)


def add_package(
    store: Store,
    actor: str,
    *,
    code: str,
    building_code: str,
    name: str,
    target_saving_bp: int,
    budget_cents: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    require_bp(target_saving_bp, "target_saving", positive=True)
    require_non_negative(budget_cents, "budget")
    note = validate.optional_text(note, "note")
    with store.transaction():
        building = require_live_building(store, building_code)
        return entity.create_row(
            store,
            actor,
            table="retrofit_packages",
            label="retrofit package",
            values={
                "code": code,
                "building_id": building["id"],
                "name": name,
                "target_saving_bp": target_saving_bp,
                "budget_cents": budget_cents,
                "status": "draft",
                "approved_by": None,
                "approved_on": None,
                "completed_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="rbpackage.add",
            entity="retrofit_package",
            detail=f"package {name} for {building_code}",
            present_row=lambda s, c: get_package(s, c),
        )


def _draft_package(store: Store, code: str) -> Row:
    row = package_row(store, code)
    if row["status"] != "draft":
        raise errors.ConflictError(
            f"package {code} is {row['status']}; measures change only while draft",
            code="package_not_draft",
        )
    return row


def add_package_measure(
    store: Store,
    actor: str,
    *,
    code: str,
    measure_code: str,
    sequence: int,
) -> Payload:
    """Bundle one approved measure of the same building, in sequence."""
    require_positive(sequence, "sequence")
    with store.transaction():
        package = _draft_package(store, code)
        measure = measure_row(store, measure_code)
        if int(measure["building_id"]) != int(package["building_id"]):
            raise errors.ValidationError(
                f"measure {measure_code} belongs to building"
                f" {measure['building_code']}, not {package['building_code']}",
                code="measure_building_mismatch",
            )
        if measure["status"] != "approved":
            raise errors.ConflictError(
                f"measure {measure_code} is {measure['status']};"
                " packages bundle approved measures",
                code="measure_not_approved",
            )
        clash = store.fetch_one(
            "SELECT retrofit_measures.code AS code FROM retrofit_package_measures"
            " JOIN retrofit_measures"
            "   ON retrofit_measures.id = retrofit_package_measures.measure_id"
            " WHERE retrofit_package_measures.package_id = ?"
            " AND (retrofit_package_measures.measure_id = ?"
            "   OR retrofit_package_measures.sequence = ?)",
            (package["id"], measure["id"], sequence),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"package {code} already bundles {clash['code']}" f" or holds sequence {sequence}",
                code="package_measure_duplicate",
            )
        store.execute(
            "INSERT INTO retrofit_package_measures"
            "(package_id, measure_id, sequence, created_at) VALUES (?, ?, ?, ?)",
            (package["id"], measure["id"], sequence, now_stamp()),
        )
        store.audit(
            actor,
            "rbpackage.measure-add",
            "retrofit_package",
            code,
            f"measure {measure_code} at {sequence}",
        )
        return get_package(store, code)


def remove_package_measure(store: Store, actor: str, *, code: str, measure_code: str) -> Payload:
    with store.transaction():
        package = _draft_package(store, code)
        measure = measure_row(store, measure_code)
        line = store.fetch_one(
            "SELECT id FROM retrofit_package_measures" " WHERE package_id = ? AND measure_id = ?",
            (package["id"], measure["id"]),
        )
        if line is None:
            raise errors.NotFoundError(
                f"measure {measure_code} is not bundled in package {code}",
                code="package_measure_not_found",
            )
        store.execute("DELETE FROM retrofit_package_measures WHERE id = ?", (line["id"],))
        store.audit(
            actor,
            "rbpackage.measure-remove",
            "retrofit_package",
            code,
            f"measure {measure_code}",
        )
        return get_package(store, code)


def _package_guard(store: Store, code: str, target: str, actor: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"package {code} was drafted by {actor};" " a second person must approve it",
            )
            totals = package_totals(store, int(row["id"]))
            if int(totals["measures"]) == 0:
                raise errors.ConflictError(
                    f"package {code} bundles no measures",
                    code="package_empty",
                )
            if int(totals["est_cost_cents"]) > int(row["budget_cents"]):
                raise errors.ConflictError(
                    f"package {code} estimates {totals['est_cost_cents']} cents"
                    f" over its {row['budget_cents']} cent budget",
                    code="package_over_budget",
                )
            saving_bp = ratio_bp(
                int(totals["est_annual_saving_wh"]),
                int(row["building_baseline_wh"]),
            )
            if saving_bp is None or saving_bp < int(row["target_saving_bp"]):
                raise errors.ConflictError(
                    f"package {code} estimated saving {saving_bp} bp falls"
                    f" short of its {row['target_saving_bp']} bp target",
                    code="package_below_target",
                )
        if target == "cancelled":
            live = store.fetch_one(
                "SELECT code FROM retrofit_installations"
                " WHERE package_id = ?"
                " AND status IN ('planned','in_progress','completed')"
                " LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"package {code} still has installation {live['code']}",
                    code="package_installation_live",
                )
        if target == "completed":
            verified = store.fetch_one(
                "SELECT code FROM retrofit_installations"
                " WHERE package_id = ? AND status = 'verified' LIMIT 1",
                (row["id"],),
            )
            if verified is None:
                raise errors.ConflictError(
                    f"package {code} completes only through a verified" " installation",
                    code="package_complete_via_installation",
                )

    return guard


def set_package_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> approved (second person, budget/target) -> in_progress
    -> completed (verified installation) / cancelled."""
    target = validate.require_choice(status, PACKAGE_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = package_row(store, code)
        entity.check_transition(
            "retrofit package", code, str(row["status"]), target, PACKAGE_TRANSITIONS
        )
        _package_guard(store, code, target, actor)(row)
        extra: dict[str, object] = {}
        if target == "approved":
            extra = {"approved_by": actor, "approved_on": day}
        if target == "completed":
            extra = {"completed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="retrofit_packages",
            label="retrofit package",
            row=row,
            target=target,
            transitions=PACKAGE_TRANSITIONS,
            audit_action="rbpackage.status",
            entity="retrofit_package",
            extra=extra,
        )
        return get_package(store, code)
