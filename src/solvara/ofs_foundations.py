"""Offshore foundations: the scour allowance every record obeys.

A foundation fixes one fixed-bottom turbine position at one
site: monopile, jacket, tripod or gravity base, its water
depth, pile diameter and embedment (both exactly zero for a
gravity base, which sits on the bed rather than in it), the
design scour depth the structure may tolerate before its
capacity case is spent, and the radius around it the scour
protection layer must cover. Every survey pit, rock campaign
and cable protection under it is judged against those two
figures, so they are registered once and never re-typed per
record. One live turbine reference per site, so the same
position cannot be registered twice and its surveys
double-counted. Approval and retirement are second-person,
and retirement needs no placement under way and no unverified
survey or cable protection left open. Survey, rock and cable
figures are derived from child rows, never typed.

Distinct from floating platforms (``fwm_*``), which ride at
anchor and have no fixed foundation for the tide to undermine,
and from offshore logistics bases (``ofl_*``), which promise
port capacity rather than seabed condition: this row is the
structure in the seabed and the erosion budget it carries.
"""

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

from solvara.ofs_foundations_records import (
    FOUNDATION_KINDS as FOUNDATION_KINDS,
    FOUNDATION_STATUSES as FOUNDATION_STATUSES,
    FOUNDATION_TRANSITIONS as FOUNDATION_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    foundation_row as foundation_row,
    protection_area_milli_m2 as protection_area_milli_m2,
    embedment_ratio_bp as embedment_ratio_bp,
    design_scour_share_bp as design_scour_share_bp,
    pile_slenderness_bp as pile_slenderness_bp,
    radius_multiple_bp as radius_multiple_bp,
    foundation_totals as foundation_totals,
    present_foundation as present_foundation,
    get_foundation as get_foundation,
)

list_foundations = entity.presenting_lister(
    "list_foundations",
    _SELECT,
    _SPEC,
    "ofs_foundations.installed_on, ofs_foundations.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "kind",
            "ofs_foundations.kind",
            validate.choice_filter(FOUNDATION_KINDS, "kind"),
        ),
        (
            "status",
            "ofs_foundations.status",
            validate.choice_filter(FOUNDATION_STATUSES, "status"),
        ),
        ("turbine_ref", "ofs_foundations.turbine_ref", validate.optional_code),
    ),
    get_foundation,
)


def require_open_foundation(store: Store, code: str) -> Row:
    """Foundation row for child records; retired ones take none."""
    row = foundation_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"offshore foundation {code} is {row['status']}",
            code="ofs_foundation_retired",
        )
    return row


def require_active_foundation(store: Store, code: str) -> Row:
    """Foundation row for rock placement; only active ones remediate."""
    row = require_open_foundation(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"offshore foundation {code} is {row['status']};"
            " rock placement needs an active foundation",
            code="ofs_foundation_not_active",
        )
    return row


def add_foundation(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    turbine_ref: str,
    kind: str,
    installed_on: str,
    water_depth_milli_m: int,
    pile_diameter_milli_m: int,
    embedment_milli_m: int,
    design_scour_milli_m: int,
    protection_radius_milli_m: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    turbine_ref = validate.require_code(turbine_ref, "turbine_ref")
    kind = validate.require_choice(kind, FOUNDATION_KINDS, "kind")
    installed = parse_day(installed_on, "installed_on").isoformat()
    validate.require_range("ofs", "water_depth_milli_m", water_depth_milli_m, 3_000, 120_000)
    validate.require_range("ofs", "pile_diameter_milli_m", pile_diameter_milli_m, 0, 15_000)
    validate.require_range("ofs", "embedment_milli_m", embedment_milli_m, 0, 60_000)
    validate.require_range("ofs", "design_scour_milli_m", design_scour_milli_m, 100, 8_000)
    validate.require_range(
        "ofs", "protection_radius_milli_m", protection_radius_milli_m, 5_000, 60_000
    )
    if kind == "gravity" and pile_diameter_milli_m != 0:
        raise errors.ValidationError(
            "a gravity base has no pile; pile_diameter_milli_m must be 0",
            code="ofs_gravity_pile_diameter",
        )
    if kind == "gravity" and embedment_milli_m != 0:
        raise errors.ValidationError(
            "a gravity base sits on the bed; embedment_milli_m must be 0",
            code="ofs_gravity_embedment",
        )
    if kind != "gravity" and pile_diameter_milli_m == 0:
        raise errors.ValidationError(
            f"a {kind} foundation needs a positive pile_diameter_milli_m",
            code="ofs_pile_diameter_missing",
        )
    if kind != "gravity" and embedment_milli_m == 0:
        raise errors.ValidationError(
            f"a {kind} foundation needs a positive embedment_milli_m",
            code="ofs_embedment_missing",
        )
    if design_scour_milli_m > water_depth_milli_m:
        raise errors.ValidationError(
            "design_scour_milli_m cannot exceed water_depth_milli_m;"
            " the pit cannot be deeper than the sea above it",
            code="ofs_design_scour_above_depth",
        )
    if protection_radius_milli_m < design_scour_milli_m * 2:
        raise errors.ValidationError(
            "protection_radius_milli_m must cover at least twice the"
            " design scour depth, or the pit outgrows its protection",
            code="ofs_protection_radius_too_small",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM ofs_foundations WHERE site_id = ?"
            " AND turbine_ref = ? AND status <> 'retired'",
            (site["id"], turbine_ref),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live foundation"
                f" {clash['code']} for turbine {turbine_ref}",
                code="ofs_foundation_duplicate_turbine",
            )
        return entity.create_row(
            store,
            actor,
            table="ofs_foundations",
            label="offshore foundation",
            values={
                "code": code,
                "site_id": site["id"],
                "turbine_ref": turbine_ref,
                "kind": kind,
                "status": "draft",
                "installed_on": installed,
                "water_depth_milli_m": water_depth_milli_m,
                "pile_diameter_milli_m": pile_diameter_milli_m,
                "embedment_milli_m": embedment_milli_m,
                "design_scour_milli_m": design_scour_milli_m,
                "protection_radius_milli_m": protection_radius_milli_m,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="ofsfdn.add",
            entity="ofs_foundation",
            detail=f"{site_code} {kind} {turbine_ref}",
            present_row=lambda s, c: get_foundation(s, c),
        )


def set_foundation_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, FOUNDATION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = foundation_row(store, code)
        entity.check_transition(
            "offshore foundation",
            code,
            str(row["status"]),
            target,
            FOUNDATION_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes installed_on" f" {row['installed_on']}",
                    code="ofs_foundation_activated_before_installed",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "offshore foundation",
                    code,
                    "registered",
                    "approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "offshore foundation",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes installed_on" f" {row['installed_on']}",
                    code="ofs_foundation_retired_before_installed",
                )
            entity.require_no_blockers(
                store,
                row,
                "offshore foundation",
                (
                    (
                        "SELECT code FROM ofs_rock_placements"
                        " WHERE foundation_id = ?"
                        " AND status = 'placing'"
                        " ORDER BY code LIMIT 1",
                        "rock placement under way",
                        "ofs_foundation_placement_placing",
                    ),
                    (
                        "SELECT code FROM ofs_surveys"
                        " WHERE foundation_id = ?"
                        " AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified scour survey",
                        "ofs_foundation_surveys_unverified",
                    ),
                    (
                        "SELECT code FROM ofs_cable_protections"
                        " WHERE foundation_id = ?"
                        " AND status = 'installed'"
                        " ORDER BY code LIMIT 1",
                        "unverified cable protection",
                        "ofs_foundation_cables_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="ofs_foundations",
            label="offshore foundation",
            row=row,
            target=target,
            transitions=FOUNDATION_TRANSITIONS,
            audit_action="ofsfdn.status",
            entity="ofs_foundation",
            extra=extra,
        )
        return get_foundation(store, code)


active_share_bp = share_checker("status", "active")
