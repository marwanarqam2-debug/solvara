"""Green hydrogen production: electrolysers and daily production records.

An electrolyser is registered against one site with a technology
(PEM, alkaline or solid-oxide), a rated capacity, a stack count and a
nameplate efficiency; it moves commissioning -> operational, may dip
into maintenance and return, and decommissioning is terminal (and
refused while draft production records still await confirmation).

Production is recorded per electrolyser per day: operating hours,
electricity consumed, hydrogen produced and water consumed. Specific
consumption (kWh per kg) is derived exactly from electricity and
output and stored with the record; physically implausible values are
refused at entry, while deviation from the nameplate-efficiency
expectation is reported by the outlier report rather than blocked,
because a drifting stack is exactly what operators need to see. The
lower heating value of hydrogen (33.33 kWh/kg) anchors the
expectation: expected specific consumption is LHV / efficiency.

Records move draft -> confirmed (second person) -> locked; only
confirmed and locked production counts toward report totals.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, sites
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import (
    format_milliunits,
    half_up_div,
    require_positive,
)
from solvara.validate import (
    choice_filter,
    optional_code,
    optional_text,
    require_choice,
    require_code,
)

TECHNOLOGIES = ("pem", "alkaline", "soec")
ELECTROLYSER_STATUSES = ("commissioning", "operational", "maintenance", "decommissioned")

# Hydrogen lower heating value, milli-kWh per kg (33.33 kWh/kg).
LHV_MILLI_KWH_PER_KG = 33_330
# Entry band for specific consumption: below the LHV is impossible,
# above 100 kWh/kg no electrolyser technology operates.
MIN_SPECIFIC_MILLI = LHV_MILLI_KWH_PER_KG
MAX_SPECIFIC_MILLI = 100_000
# Stoichiometric water demand is 9 litres per kg; allow process
# recovery down to 7 before calling the record impossible.
MIN_WATER_LITRES_PER_KG = 7
MIN_EFFICIENCY_BP = 3_000
MAX_EFFICIENCY_BP = 9_500

ELECTROLYSER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "commissioning": ("operational", "decommissioned"),
    "operational": ("maintenance", "decommissioned"),
    "maintenance": ("operational", "decommissioned"),
    "decommissioned": (),
}

_ELECTROLYSER_SELECT = (
    "SELECT electrolysers.*, sites.code AS site_code FROM electrolysers"
    " JOIN sites ON sites.id = electrolysers.site_id"
)
_ELECTROLYSER_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "technology",
    "rated_capacity_kw",
    entity.milli_field("rated_capacity_mw", "rated_capacity_kw"),
    "stack_count",
    "efficiency_bp",
    entity.bp_field("efficiency_percent", "efficiency_bp"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
electrolyser_row = entity.row_lookup(_ELECTROLYSER_SELECT, "electrolysers", "electrolyser")


def expected_specific_milli(efficiency_bp: int) -> int:
    """Specific consumption implied by nameplate efficiency, milli-kWh/kg."""
    return half_up_div(LHV_MILLI_KWH_PER_KG * 10_000, efficiency_bp)


def specific_milli(electricity_kwh: int, hydrogen_kg_milli: int) -> int:
    """Derived specific consumption, milli-kWh per kg, half-up."""
    return half_up_div(electricity_kwh * 1_000_000, hydrogen_kg_milli)


def deviation_bp(actual_milli: int, expected_milli: int) -> int:
    """Signed deviation of actual from expected specific consumption."""
    return half_up_div((actual_milli - expected_milli) * 10_000, expected_milli)


def present_electrolyser(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ELECTROLYSER_SPEC)
    totals = store.fetch_one(
        "SELECT COUNT(*) AS records,"
        " COALESCE(SUM(CASE WHEN status IN ('confirmed','locked')"
        "   THEN hydrogen_kg_milli ELSE 0 END), 0) AS confirmed_kg_milli,"
        " COALESCE(SUM(CASE WHEN status IN ('confirmed','locked')"
        "   THEN electricity_kwh ELSE 0 END), 0) AS confirmed_kwh,"
        " COALESCE(SUM(CASE WHEN status = 'draft' THEN 1 ELSE 0 END), 0)"
        "   AS draft_records"
        " FROM hydrogen_production WHERE electrolyser_id = ?",
        (row["id"],),
    )
    totals = entity.require_written(totals)
    confirmed_kg = int(totals["confirmed_kg_milli"])
    confirmed_kwh = int(totals["confirmed_kwh"])
    presented["production_records"] = int(totals["records"])
    presented["draft_records"] = int(totals["draft_records"])
    presented["confirmed_hydrogen_kg_milli"] = confirmed_kg
    presented["confirmed_hydrogen_kg"] = format_milliunits(confirmed_kg)
    presented["confirmed_electricity_kwh"] = confirmed_kwh
    presented["lifetime_specific_milli_kwh_per_kg"] = (
        specific_milli(confirmed_kwh, confirmed_kg) if confirmed_kg else None
    )
    presented["expected_specific_milli_kwh_per_kg"] = expected_specific_milli(
        int(row["efficiency_bp"])
    )
    presented["capacity_per_stack_kw"] = half_up_div(
        int(row["rated_capacity_kw"]), int(row["stack_count"])
    )
    return presented


def get_electrolyser(store: Store, code: str) -> Payload:
    return present_electrolyser(store, electrolyser_row(store, code))


list_electrolysers = entity.presenting_lister(
    "list_electrolysers",
    _ELECTROLYSER_SELECT,
    _ELECTROLYSER_SPEC,
    "electrolysers.code",
    (
        ("site_code", "sites.code", optional_code),
        (
            "status",
            "electrolysers.status",
            choice_filter(ELECTROLYSER_STATUSES, "status"),
        ),
        (
            "technology",
            "electrolysers.technology",
            choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
    get_electrolyser,
)


def add_electrolyser(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    technology: str,
    rated_capacity_kw: int,
    stack_count: int,
    efficiency_bp: int,
    commissioned_on: str | None = None,
    note: str = "",
) -> Payload:
    code = require_code(code)
    technology = require_choice(technology, TECHNOLOGIES, "technology")
    require_positive(rated_capacity_kw, "rated_capacity")
    require_positive(stack_count, "stack_count")
    if not MIN_EFFICIENCY_BP <= efficiency_bp <= MAX_EFFICIENCY_BP:
        raise ValidationError(
            f"efficiency must be {MIN_EFFICIENCY_BP // 100}%.."
            f"{MAX_EFFICIENCY_BP // 100}%: {efficiency_bp} bp",
            code="efficiency_out_of_range",
        )
    note = optional_text(note, "note")
    commissioned = optional_day(commissioned_on, "commissioned_on")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="electrolysers",
            label="electrolyser",
            values={
                "code": code,
                "site_id": site["id"],
                "technology": technology,
                "rated_capacity_kw": rated_capacity_kw,
                "stack_count": stack_count,
                "efficiency_bp": efficiency_bp,
                "status": "commissioning",
                "commissioned_on": commissioned,
                "created_by": actor,
                "note": note,
            },
            audit_action="electrolyser.add",
            entity="electrolyser",
            detail=f"{technology} {rated_capacity_kw} kW at {site_code}",
            present_row=lambda s, c: get_electrolyser(s, c),
        )


def _set_electrolyser_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "operational" and not row["commissioned_on"]:
            raise ConflictError(
                f"electrolyser {code} has no commissioning date on record;"
                " it cannot enter operation",
                code="commissioning_date_required",
            )
        if target == "decommissioned":
            draft = store.fetch_one(
                "SELECT code FROM hydrogen_production WHERE electrolyser_id = ?"
                " AND status = 'draft' ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if draft is not None:
                raise ConflictError(
                    f"electrolyser {code} still has draft production {draft['code']};"
                    " confirm it before decommissioning",
                    code="draft_production_open",
                )

    return guard


set_electrolyser_status = entity.status_setter(
    ELECTROLYSER_STATUSES,
    table="electrolysers",
    label="electrolyser",
    lookup=electrolyser_row,
    transitions=ELECTROLYSER_TRANSITIONS,
    audit_action="electrolyser.status",
    entity="electrolyser",
    get_one=get_electrolyser,
    guard_factory=_set_electrolyser_status_guard,
)


# Production register, split into hydrogen_production.py;
# re-exported so callers keep the single ``hydrogen`` surface.
from solvara.hydrogen_production import (  # noqa: E402, I001
    PRODUCTION_STATUSES as PRODUCTION_STATUSES,
    PRODUCTION_TRANSITIONS as PRODUCTION_TRANSITIONS,
    add_production as add_production,
    get_production as get_production,
    list_production as list_production,
    present_production as present_production,
    production_row as production_row,
    set_production_status as set_production_status,
)

__all__ = [
    "PRODUCTION_STATUSES",
    "PRODUCTION_TRANSITIONS",
    "add_production",
    "get_production",
    "list_production",
    "present_production",
    "production_row",
    "set_production_status",
]
