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

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import require_open_site
from solvara.store import Row, Store
from solvara.timeutil import now_utc, parse_day
from solvara.units import (
    format_milliunits,
    half_up_div,
    ratio_bp,
    require_positive,
)

TECHNOLOGIES = ("pem", "alkaline", "soec")
ELECTROLYSER_STATUSES = ("commissioning", "operational", "maintenance", "decommissioned")
PRODUCTION_STATUSES = ("draft", "confirmed", "locked")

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
PRODUCTION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed",),
    "confirmed": ("locked",),
    "locked": (),
}

_SPEC_TAIL: entity.Spec = ("note", "created_at")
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
    *_SPEC_TAIL,
)
electrolyser_row = entity.row_lookup(_ELECTROLYSER_SELECT, "electrolysers", "electrolyser")

_PRODUCTION_SELECT = (
    "SELECT hydrogen_production.*, electrolysers.code AS electrolyser_code,"
    " electrolysers.technology AS technology,"
    " electrolysers.efficiency_bp AS efficiency_bp,"
    " electrolysers.rated_capacity_kw AS rated_capacity_kw,"
    " sites.code AS site_code FROM hydrogen_production"
    " JOIN electrolysers ON electrolysers.id = hydrogen_production.electrolyser_id"
    " JOIN sites ON sites.id = electrolysers.site_id"
)
_PRODUCTION_SPEC: entity.Spec = (
    "code",
    ("electrolyser", "electrolyser_code"),
    ("site", "site_code"),
    "technology",
    "period_on",
    "operating_hours_milli",
    entity.milli_field("operating_hours", "operating_hours_milli"),
    "electricity_kwh",
    entity.milli_field("electricity_mwh", "electricity_kwh"),
    "hydrogen_kg_milli",
    entity.milli_field("hydrogen_kg", "hydrogen_kg_milli"),
    "water_litres",
    "specific_milli_kwh_per_kg",
    entity.milli_field("specific_kwh_per_kg", "specific_milli_kwh_per_kg"),
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *_SPEC_TAIL,
)
production_row = entity.row_lookup(_PRODUCTION_SELECT, "hydrogen_production", "hydrogen production")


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


_list_electrolysers_base = entity.lister(
    "list_electrolysers",
    _ELECTROLYSER_SELECT,
    _ELECTROLYSER_SPEC,
    "electrolysers.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "electrolysers.status",
            validate.choice_filter(ELECTROLYSER_STATUSES, "status"),
        ),
        (
            "technology",
            "electrolysers.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
)


def list_electrolysers(store: Store, **filters: str | None) -> list[Payload]:
    return [
        get_electrolyser(store, str(row["code"]))
        for row in _list_electrolysers_base(store, **filters)
    ]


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
    code = validate.require_code(code)
    technology = validate.require_choice(technology, TECHNOLOGIES, "technology")
    require_positive(rated_capacity_kw, "rated_capacity")
    require_positive(stack_count, "stack_count")
    if not MIN_EFFICIENCY_BP <= efficiency_bp <= MAX_EFFICIENCY_BP:
        raise ValidationError(
            f"efficiency must be {MIN_EFFICIENCY_BP // 100}%.."
            f"{MAX_EFFICIENCY_BP // 100}%: {efficiency_bp} bp",
            code="efficiency_out_of_range",
        )
    commissioned = (
        parse_day(commissioned_on, "commissioned_on").isoformat() if commissioned_on else None
    )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = require_open_site(store, site_code)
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


def set_electrolyser_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, ELECTROLYSER_STATUSES, "status")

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

    return entity.lifecycle_status(
        store,
        actor,
        table="electrolysers",
        label="electrolyser",
        lookup=electrolyser_row,
        code=code,
        target=target,
        transitions=ELECTROLYSER_TRANSITIONS,
        audit_action="electrolyser.status",
        entity="electrolyser",
        present_row=lambda s, c, _row: get_electrolyser(s, c),
        guard=guard,
    )


def present_production(row: Row) -> Payload:
    presented = entity.present(row, _PRODUCTION_SPEC)
    expected = expected_specific_milli(int(row["efficiency_bp"]))
    actual = int(row["specific_milli_kwh_per_kg"])
    presented["expected_specific_milli_kwh_per_kg"] = expected
    presented["deviation_bp"] = deviation_bp(actual, expected)
    presented["water_litres_per_kg_milli"] = half_up_div(
        int(row["water_litres"]) * 1_000_000, int(row["hydrogen_kg_milli"])
    )
    presented["capacity_factor_bp"] = ratio_bp(
        int(row["electricity_kwh"]) * 1_000,
        int(row["rated_capacity_kw"]) * int(row["operating_hours_milli"]),
    )
    return presented


def get_production(store: Store, code: str) -> Payload:
    return present_production(production_row(store, code))


def list_production(
    store: Store,
    *,
    electrolyser_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    period_on: str | None = None,
) -> list[Payload]:
    rows = entity.list_filtered(
        store,
        _PRODUCTION_SELECT,
        _PRODUCTION_SPEC,
        "hydrogen_production.period_on, hydrogen_production.code",
        (
            ("electrolysers.code", validate.optional_code(electrolyser_code)),
            ("sites.code", validate.optional_code(site_code)),
            (
                "hydrogen_production.status",
                validate.optional_choice(status, PRODUCTION_STATUSES, "status"),
            ),
            (
                "hydrogen_production.period_on",
                parse_day(period_on, "period_on").isoformat() if period_on else None,
            ),
        ),
    )
    return [get_production(store, str(row["code"])) for row in rows]


def add_production(
    store: Store,
    actor: str,
    *,
    code: str,
    electrolyser_code: str,
    period_on: str,
    operating_hours_milli: int,
    electricity_kwh: int,
    hydrogen_kg_milli: int,
    water_litres: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    period = parse_day(period_on, "period_on")
    if not 1 <= operating_hours_milli <= 24_000:
        raise ValidationError(
            f"operating_hours must be within one day (0..24):"
            f" {format_milliunits(operating_hours_milli)}",
            code="operating_hours_out_of_range",
        )
    require_positive(electricity_kwh, "electricity")
    require_positive(hydrogen_kg_milli, "hydrogen_kg")
    require_positive(water_litres, "water_litres")
    specific = specific_milli(electricity_kwh, hydrogen_kg_milli)
    if not MIN_SPECIFIC_MILLI <= specific <= MAX_SPECIFIC_MILLI:
        raise ValidationError(
            f"specific consumption {format_milliunits(specific)} kWh/kg is"
            f" outside the physical band"
            f" {format_milliunits(MIN_SPECIFIC_MILLI)}.."
            f"{format_milliunits(MAX_SPECIFIC_MILLI)} kWh/kg",
            code="specific_consumption_out_of_band",
        )
    if water_litres * 1000 < MIN_WATER_LITRES_PER_KG * hydrogen_kg_milli:
        raise ValidationError(
            f"water {water_litres} litres is below"
            f" {MIN_WATER_LITRES_PER_KG} litres per kg for"
            f" {format_milliunits(hydrogen_kg_milli)} kg produced",
            code="water_below_stoichiometric",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        unit = electrolyser_row(store, electrolyser_code)
        if unit["status"] != "operational":
            raise ConflictError(
                f"electrolyser {electrolyser_code} is {unit['status']};"
                " only operational units record production",
                code="electrolyser_not_operational",
            )
        if unit["commissioned_on"] and period.isoformat() < str(unit["commissioned_on"]):
            raise ValidationError(
                f"period_on {period} precedes commissioning"
                f" {unit['commissioned_on']} of {electrolyser_code}",
                code="production_before_commissioning",
            )
        # Electricity cannot exceed rated capacity over the hours run.
        if electricity_kwh * 1000 > int(unit["rated_capacity_kw"]) * operating_hours_milli:
            raise ValidationError(
                f"electricity {electricity_kwh} kWh exceeds"
                f" {unit['rated_capacity_kw']} kW over"
                f" {format_milliunits(operating_hours_milli)} hours",
                code="electricity_above_capacity",
            )
        clash = store.fetch_one(
            "SELECT code FROM hydrogen_production" " WHERE electrolyser_id = ? AND period_on = ?",
            (unit["id"], period.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"electrolyser {electrolyser_code} already has production"
                f" {clash['code']} for {period}",
                code="production_period_exists",
            )
        return entity.create_row(
            store,
            actor,
            table="hydrogen_production",
            label="hydrogen production",
            values={
                "code": code,
                "electrolyser_id": unit["id"],
                "period_on": period.isoformat(),
                "operating_hours_milli": operating_hours_milli,
                "electricity_kwh": electricity_kwh,
                "hydrogen_kg_milli": hydrogen_kg_milli,
                "water_litres": water_litres,
                "specific_milli_kwh_per_kg": specific,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="hydrogen.production_add",
            entity="hydrogen_production",
            detail=(
                f"{format_milliunits(hydrogen_kg_milli)} kg on {period}"
                f" at {format_milliunits(specific)} kWh/kg"
            ),
            present_row=lambda s, c: get_production(s, c),
        )


def set_production_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> confirmed (second person) -> locked."""
    target = validate.require_choice(status, PRODUCTION_STATUSES, "status")
    day = parse_day(on, "confirmed_on").isoformat() if on else now_utc().date().isoformat()
    with store.transaction():
        row = production_row(store, code)
        entity.check_transition(
            "hydrogen production", code, str(row["status"]), target, PRODUCTION_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "confirmed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"hydrogen production {code} was recorded by {actor};"
                " a second person must confirm it",
            )
            if day < str(row["period_on"]):
                raise ValidationError(
                    f"confirmed_on {day} precedes production period {row['period_on']}",
                    code="confirmed_before_period",
                )
            extra = {"confirmed_by": actor, "confirmed_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="hydrogen_production",
            label="hydrogen production",
            row=row,
            target=target,
            transitions=PRODUCTION_TRANSITIONS,
            audit_action="hydrogen.production_status",
            entity="hydrogen_production",
            extra=extra,
        )
        return get_production(store, code)
