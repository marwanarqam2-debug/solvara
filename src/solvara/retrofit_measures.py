"""Retrofit measures and the packages that bundle them.

A measure is one intervention on one building — insulation,
glazing, a heat pump, controls — with an estimated cost, an
estimated annual saving and a lifetime. It may cite the verified
audit that recommended it, and its saving may not exceed the
building baseline: a measure cannot save more energy than the
building uses. Approval is a second-person dated decision;
installation is never declared by hand, only earned when an
installation of its package is verified.

Packages bundling measures live in retrofit_packages, re-exported
here; installation is earned through a verified package
installation there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from solvara import entity, errors, validate

if TYPE_CHECKING:
    from solvara.retrofit_packages import PACKAGE_STATUSES as PACKAGE_STATUSES
    from solvara.retrofit_packages import add_package as add_package
    from solvara.retrofit_packages import add_package_measure as add_package_measure
    from solvara.retrofit_packages import get_package as get_package
    from solvara.retrofit_packages import list_packages as list_packages
    from solvara.retrofit_packages import package_row as package_row
    from solvara.retrofit_packages import package_totals as package_totals
    from solvara.retrofit_packages import present_package as present_package
    from solvara.retrofit_packages import remove_package_measure as remove_package_measure
    from solvara.retrofit_packages import set_package_status as set_package_status
from solvara.render import Payload
from solvara.retrofit_buildings import audit_row, require_live_building
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import half_up_div, ratio_bp, require_non_negative, require_positive

MEASURE_KINDS = (
    "insulation",
    "glazing",
    "lighting",
    "hvac",
    "heat_pump",
    "controls",
    "roof",
    "solar_pv",
    "battery",
    "ventilation",
    "hot_water",
    "other",
)
MEASURE_STATUSES = ("proposed", "approved", "rejected", "installed", "superseded")
MEASURE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "proposed": ("approved", "rejected", "superseded"),
    "approved": ("installed", "superseded"),
    "rejected": (),
    "installed": (),
    "superseded": (),
}
_MEASURE_SELECT = (
    "SELECT retrofit_measures.*, retrofit_buildings.code AS building_code,"
    " retrofit_buildings.baseline_energy_wh AS building_baseline_wh,"
    " retrofit_audits.code AS audit_code FROM retrofit_measures"
    " JOIN retrofit_buildings"
    "   ON retrofit_buildings.id = retrofit_measures.building_id"
    " LEFT JOIN retrofit_audits"
    "   ON retrofit_audits.id = retrofit_measures.audit_id"
)
_MEASURE_SPEC: entity.Spec = (
    "code",
    ("building", "building_code"),
    ("audit", "audit_code"),
    "kind",
    "name",
    "est_cost_cents",
    entity.cents_field("est_cost_usd", "est_cost_cents"),
    "est_annual_saving_wh",
    entity.kwh_field("est_annual_saving_kwh", "est_annual_saving_wh"),
    "lifetime_years",
    "status",
    "decided_by",
    "decided_on",
    "created_by",
    *entity.SPEC_TAIL,
)
measure_row = entity.row_lookup(_MEASURE_SELECT, "retrofit_measures", "retrofit measure")


def present_measure(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _MEASURE_SPEC)
    saving = int(row["est_annual_saving_wh"])
    presented["saving_bp_of_baseline"] = ratio_bp(saving, int(row["building_baseline_wh"]))
    presented["lifetime_saving_wh"] = saving * int(row["lifetime_years"])
    # Cents per annual kWh saved: the one cost-effectiveness figure
    # measures of different kinds are compared by.
    presented["cost_cents_per_annual_kwh"] = half_up_div(int(row["est_cost_cents"]) * 1000, saving)
    packages = entity.require_written(
        store.fetch_one(
            "SELECT COUNT(*) AS n FROM retrofit_package_measures"
            " JOIN retrofit_packages"
            "   ON retrofit_packages.id = retrofit_package_measures.package_id"
            " WHERE retrofit_package_measures.measure_id = ?"
            " AND retrofit_packages.status != 'cancelled'",
            (row["id"],),
        )
    )
    presented["live_packages"] = int(packages["n"])
    return presented


get_measure = entity.derived_presenter(measure_row, present_measure)
list_measures = entity.presenting_lister(
    "list_measures",
    _MEASURE_SELECT,
    _MEASURE_SPEC,
    "retrofit_measures.code",
    (
        ("building_code", "retrofit_buildings.code", validate.optional_code),
        (
            "status",
            "retrofit_measures.status",
            validate.choice_filter(MEASURE_STATUSES, "status"),
        ),
        ("kind", "retrofit_measures.kind", validate.choice_filter(MEASURE_KINDS, "kind")),
    ),
    get_measure,
)


def add_measure(
    store: Store,
    actor: str,
    *,
    code: str,
    building_code: str,
    audit_code: str | None = None,
    kind: str,
    name: str,
    est_cost_cents: int,
    est_annual_saving_wh: int,
    lifetime_years: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, MEASURE_KINDS, "kind")
    name = validate.require_name(name)
    require_non_negative(est_cost_cents, "est_cost")
    require_positive(est_annual_saving_wh, "est_annual_saving")
    if not 1 <= lifetime_years <= 60:
        raise errors.ValidationError(
            f"lifetime_years must be 1..60: {lifetime_years}",
            code="lifetime_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        building = require_live_building(store, building_code)
        baseline = int(building["baseline_energy_wh"])
        if baseline > 0 and est_annual_saving_wh > baseline:
            raise errors.ValidationError(
                f"estimated saving {est_annual_saving_wh} Wh exceeds building"
                f" {building_code} baseline {baseline} Wh",
                code="saving_exceeds_baseline",
            )
        audit_id: int | None = None
        if audit_code is not None:
            audit = audit_row(store, audit_code)
            if int(audit["building_id"]) != int(building["id"]):
                raise errors.ValidationError(
                    f"audit {audit_code} belongs to building"
                    f" {audit['building_code']}, not {building_code}",
                    code="audit_building_mismatch",
                )
            if audit["status"] != "verified":
                raise errors.ConflictError(
                    f"audit {audit_code} is {audit['status']};" " measures need a verified audit",
                    code="audit_not_verified",
                )
            audit_id = int(audit["id"])
        return entity.create_row(
            store,
            actor,
            table="retrofit_measures",
            label="retrofit measure",
            values={
                "code": code,
                "building_id": building["id"],
                "audit_id": audit_id,
                "kind": kind,
                "name": name,
                "est_cost_cents": est_cost_cents,
                "est_annual_saving_wh": est_annual_saving_wh,
                "lifetime_years": lifetime_years,
                "status": "proposed",
                "decided_by": None,
                "decided_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="rbmeasure.add",
            entity="retrofit_measure",
            detail=f"{kind} measure {name} for {building_code}",
            present_row=lambda s, c: get_measure(s, c),
        )


def set_measure_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """proposed -> approved/rejected (second person) / superseded.

    ``installed`` is refused by hand: only a verified installation
    of a package containing the measure may earn it.
    """
    target = validate.require_choice(status, MEASURE_STATUSES, "status")
    day = day_or_today(on)
    with store.transaction():
        row = measure_row(store, code)
        entity.check_transition(
            "retrofit measure", code, str(row["status"]), target, MEASURE_TRANSITIONS
        )
        if target == "installed":
            raise errors.ConflictError(
                f"measure {code} is installed only through a verified" " package installation",
                code="measure_install_via_installation",
            )
        extra: dict[str, object] = {}
        if target in ("approved", "rejected"):
            entity.require_second_person(
                row["created_by"],
                actor,
                f"measure {code} was proposed by {actor};" " a second person must decide it",
            )
            extra = {"decided_by": actor, "decided_on": day}
        if target == "superseded":
            live = store.fetch_one(
                "SELECT retrofit_packages.code AS code"
                " FROM retrofit_package_measures"
                " JOIN retrofit_packages"
                "   ON retrofit_packages.id"
                "     = retrofit_package_measures.package_id"
                " WHERE retrofit_package_measures.measure_id = ?"
                " AND retrofit_packages.status IN"
                "   ('approved','in_progress','completed') LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"measure {code} is bundled in live package {live['code']}",
                    code="measure_in_live_package",
                )
        entity.apply_status_change(
            store,
            actor,
            table="retrofit_measures",
            label="retrofit measure",
            row=row,
            target=target,
            transitions=MEASURE_TRANSITIONS,
            audit_action="rbmeasure.status",
            entity="retrofit_measure",
            extra=extra,
        )
        return get_measure(store, code)


_PACKAGE_EXPORTS = frozenset(
    {
        "PACKAGE_STATUSES",
        "PACKAGE_TRANSITIONS",
        "add_package",
        "add_package_measure",
        "get_package",
        "list_packages",
        "package_row",
        "package_totals",
        "present_package",
        "remove_package_measure",
        "set_package_status",
    }
)


def __getattr__(name: str) -> object:
    """Re-export the package register without an import cycle.

    retrofit_packages imports measure_row from here, so the package
    names are resolved lazily on first attribute access instead of
    at import time.
    """
    if name in _PACKAGE_EXPORTS:
        from solvara import retrofit_packages

        return getattr(retrofit_packages, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "MEASURE_KINDS",
    "MEASURE_STATUSES",
    "PACKAGE_STATUSES",
    "add_measure",
    "add_package",
    "add_package_measure",
    "get_measure",
    "get_package",
    "list_measures",
    "list_packages",
    "measure_row",
    "package_row",
    "package_totals",
    "present_package",
    "remove_package_measure",
    "set_measure_status",
    "set_package_status",
]
