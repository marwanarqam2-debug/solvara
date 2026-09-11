"""Leading-edge protection and life-extension assessments.

Split from ``windrec_life`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``windrec_life``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_positive
from solvara.validity import horizon_months
from solvara.windrec_blades import require_live_blade

LEP_PRODUCTS = ("tape", "coating", "shell", "paint", "film")
LEP_STATUSES = ("applied", "verified", "removed", "void")
LEP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "applied": ("verified", "void"),
    "verified": ("removed",),
    "removed": (),
    "void": (),
}
ASSESSMENT_METHODS = ("load_analysis", "inspection_review", "aeroelastic", "combined")
RECOMMENDATIONS = ("extend", "monitor", "repair", "retire", "repower")
ASSESSMENT_STATUSES = ("draft", "confirmed", "locked", "void")
ASSESSMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "void"),
    "confirmed": ("locked",),
    "locked": (),
    "void": (),
}

_LEP_SELECT = (
    "SELECT wr_lep.*, wr_blades.code AS blade_code,"
    " wr_blades.length_milli_m AS blade_length_milli_m,"
    " assets.code AS asset_code FROM wr_lep"
    " JOIN wr_blades ON wr_blades.id = wr_lep.blade_id"
    " JOIN assets ON assets.id = wr_blades.asset_id"
)
_LEP_SPEC: entity.Spec = (
    "code",
    ("blade", "blade_code"),
    ("asset", "asset_code"),
    "product",
    "applied_on",
    "coverage_milli_m",
    entity.milli_field("coverage_m", "coverage_milli_m"),
    "thickness_milli_mm",
    entity.milli_field("thickness_mm", "thickness_milli_mm"),
    "warranty_months",
    "status",
    "created_by",
    "verified_by",
    "verified_on",
    *entity.SPEC_TAIL,
)
lep_row = entity.row_lookup(_LEP_SELECT, "wr_lep", "leading edge protection")


def present_lep(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _LEP_SPEC)
    presented["coverage_bp"] = ratio_bp(
        int(row["coverage_milli_m"]), int(row["blade_length_milli_m"])
    )
    presented["warranty_ends_on"] = horizon_months(
        parse_day(str(row["applied_on"]), "applied_on"), int(row["warranty_months"])
    ).isoformat()
    return presented


get_lep = entity.derived_presenter(lep_row, present_lep)
list_lep = entity.presenting_lister(
    "list_lep",
    _LEP_SELECT,
    _LEP_SPEC,
    "wr_lep.applied_on, wr_lep.code",
    (
        ("blade_code", "wr_blades.code", validate.optional_code),
        ("product", "wr_lep.product", validate.choice_filter(LEP_PRODUCTS, "product")),
        ("status", "wr_lep.status", validate.choice_filter(LEP_STATUSES, "status")),
    ),
    get_lep,
)


def add_lep(
    store: Store,
    actor: str,
    *,
    code: str,
    blade_code: str,
    product: str,
    applied_on: str,
    coverage_milli_m: int,
    thickness_milli_mm: int,
    warranty_months: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    product = validate.require_choice(product, LEP_PRODUCTS, "product")
    applied = parse_day(applied_on, "applied_on").isoformat()
    require_positive(coverage_milli_m, "coverage")
    require_positive(thickness_milli_mm, "thickness")
    if not 0 <= warranty_months <= 240:
        raise errors.ValidationError(
            "warranty_months must be between 0 and 240",
            code="warranty_months_out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        blade = require_live_blade(store, blade_code)
        if coverage_milli_m > int(blade["length_milli_m"]):
            raise errors.ValidationError(
                f"LEP coverage {coverage_milli_m} milli-m runs past the"
                f" blade tip ({blade['length_milli_m']} milli-m);"
                " refused, not clamped",
                code="lep_past_tip",
            )
        if applied < str(blade["installed_on"]):
            raise errors.ValidationError(
                "applied_on precedes blade installation",
                code="lep_before_install",
            )
        clash = store.fetch_one(
            "SELECT code FROM wr_lep WHERE blade_id = ?" " AND status IN ('applied','verified')",
            (blade["id"],),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"blade {blade_code} already has live LEP {clash['code']};"
                " remove it before applying another",
                code="lep_already_live",
            )
        return entity.create_row(
            store,
            actor,
            table="wr_lep",
            label="leading edge protection",
            values={
                "code": code,
                "blade_id": blade["id"],
                "product": product,
                "applied_on": applied,
                "coverage_milli_m": coverage_milli_m,
                "thickness_milli_mm": thickness_milli_mm,
                "warranty_months": warranty_months,
                "status": "applied",
                "created_by": actor,
                "verified_by": None,
                "verified_on": None,
                "note": note,
            },
            audit_action="bladelep.add",
            entity="blade_lep",
            detail=f"{product} on {blade_code}",
            present_row=lambda s, c: get_lep(s, c),
        )
