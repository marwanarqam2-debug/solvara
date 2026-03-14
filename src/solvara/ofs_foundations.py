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

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

FOUNDATION_KINDS = ("monopile", "jacket", "tripod", "gravity")
FOUNDATION_STATUSES = ("draft", "active", "suspended", "retired")
FOUNDATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")

_SELECT = (
    "SELECT ofs_foundations.*, sites.code AS site_code"
    " FROM ofs_foundations"
    " JOIN sites ON sites.id = ofs_foundations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "turbine_ref",
    "kind",
    "status",
    "installed_on",
    "water_depth_milli_m",
    entity.milli_field("water_depth_m", "water_depth_milli_m"),
    "pile_diameter_milli_m",
    entity.milli_field("pile_diameter_m", "pile_diameter_milli_m"),
    "embedment_milli_m",
    entity.milli_field("embedment_m", "embedment_milli_m"),
    "design_scour_milli_m",
    entity.milli_field("design_scour_m", "design_scour_milli_m"),
    "protection_radius_milli_m",
    entity.milli_field("protection_radius_m", "protection_radius_milli_m"),
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
foundation_row = entity.row_lookup(
    _SELECT, "ofs_foundations", "offshore foundation", "ofs_foundation_not_found"
)


def protection_area_milli_m2(radius_milli_m: int) -> int:
    """Protected bed area for a radius, milli-m2 (pi to 355/113)."""
    return 355 * radius_milli_m * radius_milli_m // 113_000


def embedment_ratio_bp(embedment_milli_m: int, water_depth_milli_m: int) -> int | None:
    """Embedment as a share of water depth, basis points."""
    return ratio_bp(embedment_milli_m, water_depth_milli_m)


def design_scour_share_bp(design_scour_milli_m: int, water_depth_milli_m: int) -> int | None:
    """Design scour allowance as a share of water depth, bp."""
    return ratio_bp(design_scour_milli_m, water_depth_milli_m)


def pile_slenderness_bp(embedment_milli_m: int, pile_diameter_milli_m: int) -> int | None:
    """Embedment over pile diameter in bp; None for gravity bases."""
    if pile_diameter_milli_m == 0:
        return None
    return ratio_bp(embedment_milli_m, pile_diameter_milli_m)


def radius_multiple_bp(
    protection_radius_milli_m: int, pile_diameter_milli_m: int
) -> int | None:
    """Protection radius as a multiple of pile diameter, bp."""
    if pile_diameter_milli_m == 0:
        return None
    return ratio_bp(protection_radius_milli_m, pile_diameter_milli_m)


def foundation_totals(store: Store, foundation_id: object) -> Row:
    """Child-record figures derived from survey/rock/cable rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status <> 'void')"
            "   AS surveys,"
            " (SELECT COUNT(*) FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status = 'verified')"
            "   AS verified_surveys,"
            " (SELECT COUNT(*) FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status = 'recorded')"
            "   AS unverified_surveys,"
            " (SELECT MAX(max_scour_milli_m) FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status <> 'void')"
            "   AS deepest_scour_milli_m,"
            " (SELECT max_scour_milli_m FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status = 'verified'"
            "   ORDER BY surveyed_on DESC, id DESC LIMIT 1)"
            "   AS latest_scour_milli_m,"
            " (SELECT coverage_bp FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status = 'verified'"
            "   ORDER BY surveyed_on DESC, id DESC LIMIT 1)"
            "   AS latest_coverage_bp,"
            " (SELECT MAX(surveyed_on) FROM ofs_surveys"
            "   WHERE foundation_id = ? AND status = 'verified')"
            "   AS latest_surveyed_on,"
            " (SELECT COUNT(*) FROM ofs_rock_placements"
            "   WHERE foundation_id = ? AND status <> 'void')"
            "   AS placements,"
            " (SELECT COUNT(*) FROM ofs_rock_placements"
            "   WHERE foundation_id = ? AND status = 'completed')"
            "   AS completed_placements,"
            " (SELECT COUNT(*) FROM ofs_rock_placements"
            "   WHERE foundation_id = ? AND status = 'placing')"
            "   AS placing_placements,"
            " (SELECT COALESCE(SUM(mass_kg), 0)"
            "   FROM ofs_rock_placements"
            "   WHERE foundation_id = ?"
            "   AND status = 'completed') AS rock_kg_total,"
            " (SELECT COUNT(*) FROM ofs_cable_protections"
            "   WHERE foundation_id = ?"
            "   AND status NOT IN ('removed','void'))"
            "   AS cable_protections,"
            " (SELECT COUNT(*) FROM ofs_cable_protections"
            "   WHERE foundation_id = ? AND status = 'verified')"
            "   AS verified_cables,"
            " (SELECT COUNT(*) FROM ofs_cable_protections"
            "   WHERE foundation_id = ? AND status = 'installed')"
            "   AS unverified_cables",
            (foundation_id,) * 14,
        )
    )


def present_foundation(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = foundation_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "surveys",
            "verified_surveys",
            "unverified_surveys",
            "placements",
            "completed_placements",
            "placing_placements",
            "rock_kg_total",
            "cable_protections",
            "verified_cables",
            "unverified_cables",
        )
    )
    presented["deepest_scour_milli_m"] = totals["deepest_scour_milli_m"]
    presented["latest_scour_milli_m"] = totals["latest_scour_milli_m"]
    presented["latest_coverage_bp"] = totals["latest_coverage_bp"]
    presented["latest_surveyed_on"] = totals["latest_surveyed_on"]
    presented["protection_area_milli_m2"] = protection_area_milli_m2(
        int(row["protection_radius_milli_m"])
    )
    presented["embedment_ratio_bp"] = embedment_ratio_bp(
        int(row["embedment_milli_m"]), int(row["water_depth_milli_m"])
    )
    presented["design_scour_share_bp"] = design_scour_share_bp(
        int(row["design_scour_milli_m"]), int(row["water_depth_milli_m"])
    )
    presented["pile_slenderness_bp"] = pile_slenderness_bp(
        int(row["embedment_milli_m"]), int(row["pile_diameter_milli_m"])
    )
    presented["radius_multiple_bp"] = radius_multiple_bp(
        int(row["protection_radius_milli_m"]),
        int(row["pile_diameter_milli_m"]),
    )
    return presented


get_foundation = entity.derived_presenter(foundation_row, present_foundation)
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


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"ofs_{label}_out_of_range",
        )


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
    _require_range("water_depth_milli_m", water_depth_milli_m, 3_000, 120_000)
    _require_range("pile_diameter_milli_m", pile_diameter_milli_m, 0, 15_000)
    _require_range("embedment_milli_m", embedment_milli_m, 0, 60_000)
    _require_range("design_scour_milli_m", design_scour_milli_m, 100, 8_000)
    _require_range(
        "protection_radius_milli_m", protection_radius_milli_m, 5_000, 60_000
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
                    f"activation on {day} precedes installed_on"
                    f" {row['installed_on']}",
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
                    f"retired_on {day} precedes installed_on"
                    f" {row['installed_on']}",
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


def active_share_bp(foundations: list[Payload]) -> int | None:
    """Share of listed foundations currently active, basis points."""
    active = sum(1 for row in foundations if row["status"] == "active")
    return ratio_bp(active, len(foundations))
