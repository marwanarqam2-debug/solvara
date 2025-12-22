"""Floating wind units: the platform envelope itself.

A unit fixes what every mooring line, survey and integrity check
is judged against: the site and array it belongs to, platform and
anchor kinds, water depth, turbine rating, rotor diameter and
hub height (the blade tip must clear the sea by ten metres), the
per-line design tension, the watch-circle radius the platform
may wander inside (never wider than the water is deep) and the
planned mooring-line count. Approval is second-person and needs
an array reference, the full planned spread of live lines, and a
weakest line whose minimum breaking load holds at least twice
the design tension -- a spread that cannot hold twice its design
load on its weakest leg is not a mooring system, it is a hope.
Going operating needs every planned line operating; retiring
needs every line stood down and no unverified survey or check
left open. Line totals, tension utilisation and offset against
the watch circle are derived from line and verified survey rows,
never typed. Distinct from the generic wind register, which
models turbines and production but not station-keeping.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp, require_positive

UNIT_STATUSES = ("draft", "approved", "operating", "suspended", "retired")
UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "retired"),
    "approved": ("operating", "retired"),
    "operating": ("suspended", "retired"),
    "suspended": ("operating", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "approved", "operating", "suspended")
PLATFORM_KINDS = ("semi_submersible", "spar", "tension_leg", "barge")
ANCHOR_KINDS = ("drag_embedment", "suction_pile", "driven_pile", "gravity", "plate")
MIN_DEPTH_MILLI_M = 10_000
MAX_DEPTH_MILLI_M = 2_000_000
MIN_TIP_CLEARANCE_MILLI_M = 10_000
MIN_PLANNED_LINES = 3
MAX_PLANNED_LINES = 24
DESIGN_SAFETY_FACTOR = 2

_SELECT = (
    "SELECT fwm_units.*, sites.code AS site_code,"
    " sites.status AS site_status FROM fwm_units"
    " JOIN sites ON sites.id = fwm_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "status",
    "platform_kind",
    "anchor_kind",
    "array_ref",
    "water_depth_milli_m",
    entity.milli_field("water_depth_m", "water_depth_milli_m"),
    "rated_w",
    entity.kw_field("rated_kw", "rated_w"),
    "rotor_diameter_milli_m",
    entity.milli_field("rotor_diameter_m", "rotor_diameter_milli_m"),
    "hub_height_milli_m",
    entity.milli_field("hub_height_m", "hub_height_milli_m"),
    "design_tension_milli_kn",
    entity.milli_field("design_tension_kn", "design_tension_milli_kn"),
    "watch_circle_milli_m",
    entity.milli_field("watch_circle_m", "watch_circle_milli_m"),
    "planned_lines",
    "starts_on",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_SELECT, "fwm_units", "floating wind unit", "fwm_unit_not_found")


def line_totals(store: Store, unit_id: object) -> Row:
    """Line counts and breaking-load figures from live rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(status NOT IN ('void','retired')), 0) AS lines,"
            " COALESCE(SUM(status = 'operating'), 0) AS operating_lines,"
            " COALESCE(SUM(status = 'maintenance'), 0)"
            "   AS maintenance_lines,"
            " COALESCE(SUM(CASE WHEN status NOT IN ('void','retired')"
            "   THEN length_milli_m END), 0) AS line_length_milli_m,"
            " COALESCE(MIN(CASE WHEN status NOT IN ('void','retired')"
            "   THEN min_breaking_milli_kn END), 0)"
            "   AS weakest_breaking_milli_kn,"
            " COALESCE(SUM(CASE WHEN status = 'operating'"
            "   THEN pretension_milli_kn END), 0)"
            "   AS operating_pretension_milli_kn"
            " FROM fwm_lines WHERE unit_id = ?",
            (unit_id,),
        )
    )


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    spread = line_totals(store, row["id"])
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM fwm_surveys WHERE unit_id = ?"
            "   AND status = 'verified') AS verified_surveys,"
            " (SELECT COUNT(*) FROM fwm_surveys WHERE unit_id = ?"
            "   AND status = 'recorded') AS unverified_surveys,"
            " (SELECT COALESCE(MAX(max_tension_milli_kn), 0)"
            "   FROM fwm_surveys WHERE unit_id = ?"
            "   AND status = 'verified') AS peak_tension_milli_kn,"
            " (SELECT COALESCE(MAX(offset_milli_m), 0)"
            "   FROM fwm_surveys WHERE unit_id = ?"
            "   AND status = 'verified') AS peak_offset_milli_m,"
            " (SELECT COUNT(*) FROM fwm_checks WHERE unit_id = ?"
            "   AND status = 'recorded') AS unverified_checks,"
            " (SELECT COUNT(*) FROM fwm_checks WHERE unit_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_checks",
            (row["id"],) * 6,
        )
    )
    presented.update(
        entity.int_totals(
            spread,
            "lines",
            "operating_lines",
            "maintenance_lines",
            "line_length_milli_m",
            "weakest_breaking_milli_kn",
            "operating_pretension_milli_kn",
        )
    )
    presented.update(
        entity.int_totals(
            counts,
            "verified_surveys",
            "unverified_surveys",
            "peak_tension_milli_kn",
            "peak_offset_milli_m",
            "unverified_checks",
            "failed_checks",
        )
    )
    design_kn = int(row["design_tension_milli_kn"])
    planned = int(row["planned_lines"])
    presented["tip_clearance_milli_m"] = int(row["hub_height_milli_m"]) - (
        int(row["rotor_diameter_milli_m"]) // 2
    )
    presented["watch_circle_bp_of_depth"] = ratio_bp(
        int(row["watch_circle_milli_m"]), int(row["water_depth_milli_m"])
    )
    presented["line_cover_bp"] = ratio_bp(int(spread["lines"]), planned)
    presented["operating_line_cover_bp"] = ratio_bp(int(spread["operating_lines"]), planned)
    presented["weakest_safety_factor_bp"] = (
        None
        if not int(spread["lines"])
        else ratio_bp(int(spread["weakest_breaking_milli_kn"]), design_kn)
    )
    presented["peak_tension_bp_of_design"] = (
        None
        if not int(counts["verified_surveys"])
        else ratio_bp(int(counts["peak_tension_milli_kn"]), design_kn)
    )
    presented["peak_offset_bp_of_watch"] = (
        None
        if not int(counts["verified_surveys"])
        else ratio_bp(int(counts["peak_offset_milli_m"]), int(row["watch_circle_milli_m"]))
    )
    return presented


get_unit = entity.derived_presenter(unit_row, present_unit)
list_units = entity.presenting_lister(
    "list_units",
    _SELECT,
    _SPEC,
    "fwm_units.starts_on, fwm_units.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "fwm_units.status", validate.choice_filter(UNIT_STATUSES, "status")),
        (
            "platform_kind",
            "fwm_units.platform_kind",
            validate.choice_filter(PLATFORM_KINDS, "platform_kind"),
        ),
        (
            "anchor_kind",
            "fwm_units.anchor_kind",
            validate.choice_filter(ANCHOR_KINDS, "anchor_kind"),
        ),
    ),
    get_unit,
)


def require_open_unit(store: Store, code: str) -> Row:
    """Unit row for a child record; retired units take none."""
    row = unit_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"floating wind unit {code} is {row['status']}",
            code="fwm_unit_closed",
        )
    return row


def add_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    platform_kind: str,
    anchor_kind: str,
    water_depth_milli_m: int,
    rated_w: int,
    rotor_diameter_milli_m: int,
    hub_height_milli_m: int,
    design_tension_milli_kn: int,
    watch_circle_milli_m: int,
    planned_lines: int,
    starts_on: str,
    array_ref: str = "",
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    platform_kind = validate.require_choice(platform_kind, PLATFORM_KINDS, "platform_kind")
    anchor_kind = validate.require_choice(anchor_kind, ANCHOR_KINDS, "anchor_kind")
    if not MIN_DEPTH_MILLI_M <= water_depth_milli_m <= MAX_DEPTH_MILLI_M:
        raise errors.ValidationError(
            "water depth must be between 10 and 2000 m",
            code="fwm_depth_out_of_range",
        )
    require_positive(rated_w, "rated")
    require_positive(rotor_diameter_milli_m, "rotor_diameter")
    require_positive(hub_height_milli_m, "hub_height")
    if hub_height_milli_m * 2 < rotor_diameter_milli_m + 2 * MIN_TIP_CLEARANCE_MILLI_M:
        raise errors.ValidationError(
            "blade tip must clear the sea by at least 10 m",
            code="fwm_tip_clearance_too_small",
        )
    require_positive(design_tension_milli_kn, "design_tension")
    require_positive(watch_circle_milli_m, "watch_circle")
    if watch_circle_milli_m > water_depth_milli_m:
        raise errors.ValidationError(
            "watch circle may not be wider than the water is deep",
            code="fwm_watch_circle_above_depth",
        )
    if not MIN_PLANNED_LINES <= planned_lines <= MAX_PLANNED_LINES:
        raise errors.ValidationError(
            "planned lines must be between 3 and 24",
            code="fwm_planned_lines_out_of_range",
        )
    starts = parse_day(starts_on, "starts_on").isoformat()
    array_ref = validate.optional_text(array_ref, "array_ref", max_len=80)
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="fwm_units",
            label="floating wind unit",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "status": "draft",
                "platform_kind": platform_kind,
                "anchor_kind": anchor_kind,
                "array_ref": array_ref,
                "water_depth_milli_m": water_depth_milli_m,
                "rated_w": rated_w,
                "rotor_diameter_milli_m": rotor_diameter_milli_m,
                "hub_height_milli_m": hub_height_milli_m,
                "design_tension_milli_kn": design_tension_milli_kn,
                "watch_circle_milli_m": watch_circle_milli_m,
                "planned_lines": planned_lines,
                "starts_on": starts,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="fwmunit.add",
            entity="fwm_unit",
            detail=(
                f"{site_code} {platform_kind} depth {water_depth_milli_m}" f" lines {planned_lines}"
            ),
            present_row=lambda s, c: get_unit(s, c),
        )


def _approval_guard(store: Store, row: Row) -> None:
    if not str(row["array_ref"]).strip():
        raise errors.ConflictError(
            f"floating wind unit {row['code']} has no array_ref",
            code="fwm_array_ref_missing",
        )
    spread = line_totals(store, row["id"])
    if int(spread["lines"]) < int(row["planned_lines"]):
        raise errors.ConflictError(
            f"floating wind unit {row['code']} has {spread['lines']} live"
            f" lines of {row['planned_lines']} planned",
            code="fwm_spread_incomplete",
        )
    weakest = int(spread["weakest_breaking_milli_kn"])
    if weakest < int(row["design_tension_milli_kn"]) * DESIGN_SAFETY_FACTOR:
        raise errors.ConflictError(
            f"weakest line breaking load {weakest} milli-kN holds less"
            f" than twice the design tension"
            f" {row['design_tension_milli_kn']} milli-kN",
            code="fwm_weakest_line_under_strength",
        )


def _retire_guard(store: Store, row: Row) -> None:
    blockers = (
        (
            "SELECT code FROM fwm_lines WHERE unit_id = ?"
            " AND status IN ('operating','maintenance')"
            " ORDER BY code LIMIT 1",
            "line still operating",
            "fwm_lines_operating",
        ),
        (
            "SELECT code FROM fwm_surveys WHERE unit_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified survey",
            "fwm_surveys_unverified",
        ),
        (
            "SELECT code FROM fwm_checks WHERE unit_id = ?"
            " AND status = 'recorded' ORDER BY code LIMIT 1",
            "unverified check",
            "fwm_checks_unverified",
        ),
    )
    for sql, label, error_code in blockers:
        found = store.fetch_one(sql, (row["id"],))
        if found is not None:
            raise errors.ConflictError(
                f"floating wind unit {row['code']} still has" f" {label} {found['code']}",
                code=error_code,
            )


def set_unit_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, UNIT_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = unit_row(store, code)
        entity.check_transition(
            "floating wind unit", code, str(row["status"]), target, UNIT_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.second_person(
                row,
                "created_by",
                actor,
                "floating wind unit",
                code,
                "drafted",
                "approve it",
            )
            _approval_guard(store, row)
            extra = {"approved_by": actor, "approved_on": day}
        if target == "operating":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            operating = int(line_totals(store, row["id"])["operating_lines"])
            if operating < int(row["planned_lines"]):
                raise errors.ConflictError(
                    f"floating wind unit {code} has {operating} operating"
                    f" lines of {row['planned_lines']} planned",
                    code="fwm_lines_not_operating",
                )
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "floating wind unit",
                code,
                "drafted",
                "retire it",
            )
            if day < str(row["starts_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes starts_on {row['starts_on']}",
                    code="fwm_retired_before_start",
                )
            _retire_guard(store, row)
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="fwm_units",
            label="floating wind unit",
            row=row,
            target=target,
            transitions=UNIT_TRANSITIONS,
            audit_action="fwmunit.status",
            entity="fwm_unit",
            extra=extra,
        )
        return get_unit(store, code)
