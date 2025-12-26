"""Floating wind mooring lines: one leg of the spread.

Each row is one mooring line -- chain, wire rope or synthetic
fibre -- stated by length, diameter, minimum breaking load,
pretension and the azimuth it leaves the fairlead on. Scope
(line length over water depth) is derived and sanity-banded: a
line shorter than the depth cannot reach its anchor, and one
beyond twelve times the depth is a scope no station-keeping
design claims, so the register refuses both rather than storing
a fantasy spread. Pretension may not exceed the unit design
tension, breaking load must hold at least twice pretension, no
two live lines share an azimuth, and the live spread may not
outgrow the planned line count -- a replacement line waits for
the failed one to retire or void. Lines move planned ->
installed -> operating, with maintenance, retirement and void;
commissioning into operating is second-person and dated, and a
line with an unverified check against it may not retire until
the check is decided.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara import fwm_units as units
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import ratio_bp, require_positive

LINE_KINDS = ("chain", "wire_rope", "synthetic_fibre")
LINE_STATUSES = ("planned", "installed", "operating", "maintenance", "retired", "void")
LINE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("installed", "void"),
    "installed": ("operating", "retired", "void"),
    "operating": ("maintenance", "retired"),
    "maintenance": ("operating", "retired"),
    "retired": (),
    "void": (),
}
MIN_DIAMETER_MILLI_MM = 10_000
MAX_DIAMETER_MILLI_MM = 400_000
MAX_SCOPE = 12

_SELECT = (
    "SELECT fwm_lines.*, fwm_units.code AS unit_code,"
    " fwm_units.status AS unit_status,"
    " fwm_units.water_depth_milli_m AS unit_depth_milli_m,"
    " fwm_units.design_tension_milli_kn AS unit_design_tension_milli_kn,"
    " sites.code AS site_code FROM fwm_lines"
    " JOIN fwm_units ON fwm_units.id = fwm_lines.unit_id"
    " JOIN sites ON sites.id = fwm_units.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "kind",
    "length_milli_m",
    entity.milli_field("length_m", "length_milli_m"),
    "diameter_milli_mm",
    entity.milli_field("diameter_mm", "diameter_milli_mm"),
    "min_breaking_milli_kn",
    entity.milli_field("min_breaking_kn", "min_breaking_milli_kn"),
    "pretension_milli_kn",
    entity.milli_field("pretension_kn", "pretension_milli_kn"),
    "azimuth_milli_deg",
    entity.milli_field("azimuth_deg", "azimuth_milli_deg"),
    "status",
    "created_by",
    "commissioned_by",
    "commissioned_on",
    *entity.SPEC_TAIL,
)
line_row = entity.row_lookup(_SELECT, "fwm_lines", "mooring line", "fwm_line_not_found")


def scope_bp(length_milli_m: int, depth_milli_m: int) -> int | None:
    """Line length over water depth, in basis points of depth."""
    return ratio_bp(length_milli_m, depth_milli_m)


def present_line(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    counts = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM fwm_checks WHERE line_id = ?"
            "   AND status = 'recorded') AS unverified_checks,"
            " (SELECT COUNT(*) FROM fwm_checks WHERE line_id = ?"
            "   AND status = 'verified' AND result = 'fail')"
            "   AS failed_checks",
            (row["id"],) * 2,
        )
    )
    presented["scope_bp"] = scope_bp(int(row["length_milli_m"]), int(row["unit_depth_milli_m"]))
    presented["pretension_bp_of_design"] = ratio_bp(
        int(row["pretension_milli_kn"]), int(row["unit_design_tension_milli_kn"])
    )
    presented["safety_factor_bp"] = ratio_bp(
        int(row["min_breaking_milli_kn"]), int(row["pretension_milli_kn"])
    )
    presented["breaking_bp_of_design"] = ratio_bp(
        int(row["min_breaking_milli_kn"]), int(row["unit_design_tension_milli_kn"])
    )
    presented["unit_status"] = row["unit_status"]
    presented.update(entity.int_totals(counts, "unverified_checks", "failed_checks"))
    return presented


get_line = entity.derived_presenter(line_row, present_line)
list_lines = entity.presenting_lister(
    "list_lines",
    _SELECT,
    _SPEC,
    "fwm_lines.azimuth_milli_deg, fwm_lines.code",
    (
        ("unit_code", "fwm_units.code", validate.optional_code),
        ("kind", "fwm_lines.kind", validate.choice_filter(LINE_KINDS, "kind")),
        ("status", "fwm_lines.status", validate.choice_filter(LINE_STATUSES, "status")),
    ),
    get_line,
)


def add_line(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    kind: str,
    length_milli_m: int,
    diameter_milli_mm: int,
    min_breaking_milli_kn: int,
    pretension_milli_kn: int,
    azimuth_milli_deg: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, LINE_KINDS, "kind")
    require_positive(length_milli_m, "length")
    if not MIN_DIAMETER_MILLI_MM <= diameter_milli_mm <= MAX_DIAMETER_MILLI_MM:
        raise errors.ValidationError(
            "diameter must be between 10 and 400 mm",
            code="fwm_diameter_out_of_range",
        )
    require_positive(min_breaking_milli_kn, "min_breaking")
    require_positive(pretension_milli_kn, "pretension")
    if min_breaking_milli_kn < pretension_milli_kn * 2:
        raise errors.ValidationError(
            "minimum breaking load must hold at least twice pretension",
            code="fwm_breaking_below_pretension_factor",
        )
    if not 0 <= azimuth_milli_deg <= 360_000:
        raise errors.ValidationError(
            "azimuth must be between 0 and 360 degrees",
            code="fwm_azimuth_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = units.require_open_unit(store, unit_code)
        depth = int(unit["water_depth_milli_m"])
        if length_milli_m < depth:
            raise errors.ConflictError(
                f"line length {length_milli_m} milli-m cannot reach an"
                f" anchor in {depth} milli-m of water at {unit_code}",
                code="fwm_line_shorter_than_depth",
            )
        if length_milli_m > depth * MAX_SCOPE:
            raise errors.ConflictError(
                f"scope beyond {MAX_SCOPE} times the water depth at"
                f" {unit_code} is not a mooring design",
                code="fwm_scope_too_large",
            )
        if pretension_milli_kn > int(unit["design_tension_milli_kn"]):
            raise errors.ConflictError(
                f"pretension {pretension_milli_kn} milli-kN exceeds the"
                f" design tension {unit['design_tension_milli_kn']}"
                f" milli-kN at {unit_code}",
                code="fwm_pretension_above_design",
            )
        spread = units.line_totals(store, unit["id"])
        if int(spread["lines"]) >= int(unit["planned_lines"]):
            raise errors.ConflictError(
                f"unit {unit_code} already carries its planned"
                f" {unit['planned_lines']} live lines",
                code="fwm_spread_full",
            )
        clash = store.fetch_one(
            "SELECT code FROM fwm_lines WHERE unit_id = ?"
            " AND azimuth_milli_deg = ?"
            " AND status NOT IN ('void','retired')"
            " ORDER BY code LIMIT 1",
            (unit["id"], azimuth_milli_deg),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"line {clash['code']} already leaves {unit_code} on"
                f" azimuth {azimuth_milli_deg} milli-deg",
                code="fwm_azimuth_duplicate",
            )
        return entity.create_row(
            store,
            actor,
            table="fwm_lines",
            label="mooring line",
            values={
                "code": code,
                "unit_id": unit["id"],
                "kind": kind,
                "length_milli_m": length_milli_m,
                "diameter_milli_mm": diameter_milli_mm,
                "min_breaking_milli_kn": min_breaking_milli_kn,
                "pretension_milli_kn": pretension_milli_kn,
                "azimuth_milli_deg": azimuth_milli_deg,
                "status": "planned",
                "commissioned_by": None,
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="fwmline.add",
            entity="fwm_line",
            detail=f"{kind} {length_milli_m} milli-m at {unit_code}",
            present_row=lambda s, c: get_line(s, c),
        )


def set_line_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, LINE_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = line_row(store, code)
        entity.check_transition("mooring line", code, str(row["status"]), target, LINE_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "operating" and row["status"] == "installed":
            entity.second_person(
                row,
                "created_by",
                actor,
                "mooring line",
                code,
                "recorded",
                "commission it",
            )
            if row["unit_status"] == "retired":
                raise errors.ConflictError(
                    f"floating wind unit {row['unit_code']} is retired",
                    code="fwm_unit_closed",
                )
            extra = {"commissioned_by": actor, "commissioned_on": day}
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM fwm_checks WHERE line_id = ?"
                " AND status = 'recorded' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"mooring line {code} still has" f" unverified check {found['code']}",
                    code="fwm_checks_unverified",
                )
        entity.apply_status_change(
            store,
            actor,
            table="fwm_lines",
            label="mooring line",
            row=row,
            target=target,
            transitions=LINE_TRANSITIONS,
            audit_action="fwmline.status",
            entity="fwm_line",
            extra=extra,
        )
        return get_line(store, code)
